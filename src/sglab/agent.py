"""Claude Code CLI 를 비대화형으로 한 번 호출한다. (docs/decisions.md D26~D29, D32)

안전장치는 **CLI 의 강제 수단**으로 건다(실증한 동작, 2.1.302 기준).
- `--restricted`: 파일 도구를 작업 폴더로 가두고, 코드를 실행하는 도구는 `--tools` 에 이름을 적어야만 쓸 수 있다.
  사용자 설정(훅 포함)을 무시하고 `bypassPermissions` 를 거부한다.
- `--permission-prompts none`: 허용되지 않은 호출은 묻지 않고 자동 거부한다(무인 실행이 멈추지 않는다).
- `--no-session-persistence`: 세션을 남기지 않는다. stage 사이의 전달은 sglab 이 요약으로 한다.
- 작업 폴더(cwd)는 호출하는 쪽이 정한다. 시간은 프로세스 타임아웃으로 제한하고, 넘으면 프로세스 트리를 종료한다.

격리(샌드박스)는 아니다. 에이전트는 사용자 계정 권한으로 도는 프로세스이며, 위 제한은 도구 수준의 통제다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .trace import condense_trace, cost_basis, normalize_models, normalize_usage

DEFAULT_TIMEOUT_S = 900
READ_TOOLS = ("Read", "Grep", "Glob")
# 역할(worker.md 의 workerRole)별 최소 권한. 모르는 역할은 읽기 전용이다.
ROLE_TOOLS: dict[str, tuple[str, ...]] = {
    "implement": (*READ_TOOLS, "Edit", "Write", "Bash"),
    "spec": (*READ_TOOLS, "Edit", "Write"),
    # 리뷰어는 구현자의 보고를 믿지 않고 테스트를 직접 돌려 본다. 편집 도구는 없다(D32).
    "review": (*READ_TOOLS, "Bash"),
}
# Bash 는 implement(테스트 실행과 의존성 설치)와 review(테스트 실행만)에서 켠다. 그 밖의 명령은 자동 거부된다.
DEFAULT_BASH_ALLOW = ("Bash(uv run pytest*)", "Bash(uv sync*)")
_TEST_ONLY_PREFIX = "Bash(uv run pytest"
_MAX_SYSTEM_PROMPT = 24_000  # Windows 명령줄 길이 한도(약 32k)에 여유를 둔다


class AgentError(Exception):
    """에이전트 호출 실패. status 는 시뮬레이션 종료 상태로 쓰인다(agent-error, agent-timeout, agent-not-found)."""

    def __init__(self, status: str, message: str, *, cost_usd: float | None = None, usage: dict | None = None):
        super().__init__(message)
        self.status = status
        # 실패한 호출이 쓴 비용(D59). 에이전트가 보고했으면 금액, 알 수 없으면 None. usage 는 알 수 있는 부분 토큰.
        self.cost_usd = cost_usd
        self.usage = usage or {}


def tools_for_role(role: str | None) -> tuple[str, ...]:
    return ROLE_TOOLS.get(role or "", READ_TOOLS)


def _can_edit(tools: tuple[str, ...]) -> bool:
    return "Edit" in tools or "Write" in tools


def bash_allow_for(cfg: AgentConfig, tools: tuple[str, ...]) -> tuple[str, ...]:
    """이 도구 구성에서 허용하는 셸 명령. 편집 도구가 없는 역할(리뷰어)은 테스트 실행만 허용한다(`uv sync` 는 환경을 바꾼다)."""
    if "Bash" not in tools:
        return ()
    if _can_edit(tools):
        return cfg.bash_allow
    return tuple(p for p in cfg.bash_allow if p.startswith(_TEST_ONLY_PREFIX))


def permission_mode_for(cfg: AgentConfig, tools: tuple[str, ...]) -> str | None:
    """역할이 요구하는 권한 모드. 편집 도구 없이 셸만 쓰는 역할은 `dontAsk`(허용 목록 밖은 전부 거부).

    `acceptEdits` 는 작업 폴더 안의 파일 명령(mkdir, rm 등)을 허용 목록과 무관하게 승인하므로, 고치지 않아야 할 역할에는 맞지 않는다.
    사용자가 `plan` 을 골랐으면 그대로 둔다(None). 그 밖의 역할도 설정된 모드를 쓴다(None).
    """
    if "Bash" in tools and not _can_edit(tools) and cfg.permission_mode != "plan":
        return "dontAsk"
    return None


@dataclass
class AgentConfig:
    workdir: Path
    command: tuple[str, ...] = ("claude",)
    permission_mode: str = "acceptEdits"
    timeout_s: int = DEFAULT_TIMEOUT_S
    model: str | None = None
    bash_allow: tuple[str, ...] = DEFAULT_BASH_ALLOW
    # 백엔드와 호출 환경(D51). env 는 설정에서 이름으로 가리킨 환경 변수의 **값**을 담으므로 repr 에 드러내지 않는다.
    backend: str = "claude"
    env: dict[str, str] = field(default_factory=dict, repr=False)
    cost_mode: str = "reported"  # reported=claude 가 보고한 금액 그대로 / free=무료 모델(금액 0, 정가 환산은 listCostUsd 로만 보존)
    profile: str = ""  # 설정 프로필 이름(기록용)
    base_url: str | None = None  # 호환 서버 주소(비밀이 아니다). opencode 백엔드가 제공자 정의에 쓴다(claude 는 env 로 받는다)
    state_dir: Path | None = None  # opencode 의 설정·데이터 폴더(기본 .sglab/opencode)


@dataclass
class AgentResult:
    text: str
    structured: dict | None
    cost_usd: float
    duration_ms: int
    turns: int
    denials: list[str] = field(default_factory=list)
    session_id: str = ""
    # 비용·사용량 상세와 활동 기록(D49, D50). 옛 기록·가짜 응답에는 비어 있다.
    usage: dict = field(default_factory=dict)  # 토큰 종류별(normalize_usage)
    models: list = field(default_factory=list)  # 모델별 토큰·금액(normalize_models)
    cost_basis: str = "unknown"  # list=정가 환산 추정 / 그 밖의 값은 claude 가 보고한 그대로
    stop_reason: str = ""
    trace: list = field(default_factory=list)  # 사고·도구 호출·결과·발화(condense_trace)
    list_cost_usd: float = 0.0  # cost_mode=free 일 때 claude 가 보고한 정가 환산 추정치(실제 청구액 아님)


def build_command(
    cfg: AgentConfig, *, tools: tuple[str, ...], schema: dict, system_prompt: str = "", permission_mode: str | None = None
) -> list[str]:
    if len(system_prompt) > _MAX_SYSTEM_PROMPT:
        raise AgentError("agent-error", f"시스템 프롬프트가 너무 깁니다({len(system_prompt)}자). worker 나 skill 본문을 줄이세요.")
    exe = shutil.which(cfg.command[0]) or cfg.command[0]
    cmd = [
        exe, *cfg.command[1:],
        "-p", "--output-format", "stream-json", "--verbose", "--no-session-persistence",
        "--restricted", "--permission-prompts", "none",
        "--permission-mode", permission_mode or permission_mode_for(cfg, tools) or cfg.permission_mode,
        "--json-schema", json.dumps(schema, ensure_ascii=False),
    ]
    if cfg.model:
        cmd += ["--model", cfg.model]
    if system_prompt:
        cmd += ["--append-system-prompt", system_prompt]
    allow = bash_allow_for(cfg, tools)
    if allow:
        cmd += ["--allowedTools", *allow]
    cmd += ["--tools", *tools]  # 가변 인자이므로 마지막에 둔다
    return cmd


def _kill_tree(proc: subprocess.Popen) -> None:
    """우리가 시작한 프로세스와 그 자식만 종료한다."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.kill()


def _denial_text(d: dict) -> str:
    inp = d.get("tool_input") or {}
    detail = inp.get("command") or inp.get("file_path") or inp.get("path") or ""
    return f"{d.get('tool_name', '?')} {detail}".strip()


def _parse_events(out: str) -> list[dict]:
    """stream-json 은 한 줄에 JSON 하나. 옛 단일 JSON 출력도 같은 방식으로 읽힌다. 줄 단위로 읽을 수 없으면 통째로 시도한다."""
    events = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            events = []
            break
        if isinstance(obj, dict):
            events.append(obj)
    if events:
        return events
    try:
        obj = json.loads(out)
    except ValueError:
        return []
    return [obj] if isinstance(obj, dict) else []


def partial_usage(events: list[dict]) -> dict:
    """끝까지 가지 못한 호출의 부분 토큰 사용량: assistant 메시지(id 별 마지막 값)의 usage 를 합친다."""
    by_id: dict[str, dict] = {}
    for i, e in enumerate(events):
        msg = e.get("message") if e.get("type") == "assistant" else None
        if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
            by_id[str(msg.get("id") or f"#{i}")] = msg["usage"]
    total: dict = {}
    for u in by_id.values():
        for k, v in normalize_usage(u).items():
            total[k] = total.get(k, 0) + int(v or 0)
    return total


def _failure_cost(cfg: AgentConfig, events: list[dict]) -> float | None:
    """result 이벤트가 금액을 보고했으면 그 값(무료 모드는 0), 아니면 알 수 없음(None)."""
    raw = next((e for e in reversed(events) if e.get("type") == "result"), None)
    if raw is None or raw.get("total_cost_usd") is None:
        return None
    return 0.0 if cfg.cost_mode == "free" else float(raw["total_cost_usd"])


def call_agent(
    cfg: AgentConfig, prompt: str, *, tools: tuple[str, ...], schema: dict, system_prompt: str = "", permission_mode: str | None = None
) -> AgentResult:
    """프롬프트를 stdin 으로 넘겨 `claude -p` 를 한 번 실행하고 구조화된 응답을 돌려준다."""
    cmd = build_command(cfg, tools=tools, schema=schema, system_prompt=system_prompt, permission_mode=permission_mode)
    cfg.workdir.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=cfg.workdir, env={**os.environ, **cfg.env} if cfg.env else None,  # 바이트 모드: Windows 텍스트 모드가 \n 을 \r\n 으로 바꾸지 않게 한다
        )
    except FileNotFoundError as err:
        raise AgentError("agent-not-found", f"에이전트 명령을 찾을 수 없습니다: {cfg.command[0]}") from err
    try:
        out_b, err_b = proc.communicate(prompt.encode("utf-8"), timeout=cfg.timeout_s)
    except subprocess.TimeoutExpired as err:
        _kill_tree(proc)
        try:
            partial, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            partial = b""
        events = _parse_events((partial or b"").decode("utf-8", errors="replace"))
        raise AgentError("agent-timeout", f"stage 타임아웃({cfg.timeout_s}초)을 넘겨 에이전트를 종료했습니다.",
                         cost_usd=_failure_cost(cfg, events), usage=partial_usage(events)) from err
    except KeyboardInterrupt:  # Ctrl+C: 자식 프로세스 트리를 남기지 않는다
        _kill_tree(proc)
        raise
    out = out_b.decode("utf-8", errors="replace")
    err_text = err_b.decode("utf-8", errors="replace")
    events = _parse_events(out)
    if proc.returncode != 0:
        raise AgentError("agent-error", f"에이전트가 종료 코드 {proc.returncode} 로 끝났습니다: {(err_text or out)[-500:].strip()}",
                         cost_usd=_failure_cost(cfg, events), usage=partial_usage(events))
    raw = next((e for e in reversed(events) if e.get("type") == "result"), None) or (events[-1] if len(events) == 1 else None)
    if raw is None:
        raise AgentError("agent-error", f"에이전트 출력이 JSON 이 아닙니다: {out[:300].strip()}")
    if raw.get("is_error"):
        raise AgentError("agent-error", f"에이전트가 오류를 보고했습니다: {str(raw.get('result', ''))[:500]}",
                         cost_usd=_failure_cost(cfg, events), usage=normalize_usage(raw.get("usage")) or partial_usage(events))
    structured = raw.get("structured_output")
    if structured is None:  # 일부 버전은 result 문자열에 JSON 을 담는다
        try:
            parsed = json.loads(raw.get("result") or "")
            structured = parsed if isinstance(parsed, dict) else None
        except ValueError:
            structured = None
    models = normalize_models(raw.get("modelUsage"))
    cost = float(raw.get("total_cost_usd") or 0.0)
    list_cost = 0.0
    basis = cost_basis(models)
    if cfg.cost_mode == "free":  # 무료 모델: 정가 환산 추정치는 비용이 아니다(D51). 추정치는 따로 보존한다.
        list_cost, cost, basis = cost, 0.0, "free"
        models = [{**m, "listCostUsd": m["costUsd"], "costUsd": 0.0, "costBasis": "free"} for m in models]
    return AgentResult(
        text=str(raw.get("result") or ""),
        structured=structured,
        cost_usd=cost,
        duration_ms=int(raw.get("duration_ms") or 0),
        turns=int(raw.get("num_turns") or 0),
        denials=[_denial_text(d) for d in raw.get("permission_denials") or [] if isinstance(d, dict)],
        session_id=str(raw.get("session_id") or ""),
        usage=normalize_usage(raw.get("usage")),
        models=models,
        cost_basis=basis,
        list_cost_usd=list_cost,
        stop_reason=str(raw.get("stop_reason") or ""),
        trace=condense_trace(events),
    )
