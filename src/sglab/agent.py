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
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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

    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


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


@dataclass
class AgentResult:
    text: str
    structured: dict | None
    cost_usd: float
    duration_ms: int
    turns: int
    denials: list[str] = field(default_factory=list)
    session_id: str = ""


def build_command(
    cfg: AgentConfig, *, tools: tuple[str, ...], schema: dict, system_prompt: str = "", permission_mode: str | None = None
) -> list[str]:
    if len(system_prompt) > _MAX_SYSTEM_PROMPT:
        raise AgentError("agent-error", f"시스템 프롬프트가 너무 깁니다({len(system_prompt)}자). worker 나 skill 본문을 줄이세요.")
    exe = shutil.which(cfg.command[0]) or cfg.command[0]
    cmd = [
        exe, *cfg.command[1:],
        "-p", "--output-format", "json", "--no-session-persistence",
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


def call_agent(
    cfg: AgentConfig, prompt: str, *, tools: tuple[str, ...], schema: dict, system_prompt: str = "", permission_mode: str | None = None
) -> AgentResult:
    """프롬프트를 stdin 으로 넘겨 `claude -p` 를 한 번 실행하고 구조화된 응답을 돌려준다."""
    cmd = build_command(cfg, tools=tools, schema=schema, system_prompt=system_prompt, permission_mode=permission_mode)
    cfg.workdir.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=cfg.workdir,  # 바이트 모드: Windows 텍스트 모드가 \n 을 \r\n 으로 바꾸지 않게 한다
        )
    except FileNotFoundError as err:
        raise AgentError("agent-not-found", f"에이전트 명령을 찾을 수 없습니다: {cfg.command[0]}") from err
    try:
        out_b, err_b = proc.communicate(prompt.encode("utf-8"), timeout=cfg.timeout_s)
    except subprocess.TimeoutExpired as err:
        _kill_tree(proc)
        proc.communicate()
        raise AgentError("agent-timeout", f"stage 타임아웃({cfg.timeout_s}초)을 넘겨 에이전트를 종료했습니다.") from err
    except KeyboardInterrupt:  # Ctrl+C: 자식 프로세스 트리를 남기지 않는다
        _kill_tree(proc)
        raise
    out = out_b.decode("utf-8", errors="replace")
    err_text = err_b.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise AgentError("agent-error", f"에이전트가 종료 코드 {proc.returncode} 로 끝났습니다: {(err_text or out)[-500:].strip()}")
    try:
        raw: dict[str, Any] = json.loads(out)
    except ValueError as err:
        raise AgentError("agent-error", f"에이전트 출력이 JSON 이 아닙니다: {out[:300].strip()}") from err
    if raw.get("is_error"):
        raise AgentError("agent-error", f"에이전트가 오류를 보고했습니다: {str(raw.get('result', ''))[:500]}")
    structured = raw.get("structured_output")
    if structured is None:  # 일부 버전은 result 문자열에 JSON 을 담는다
        try:
            parsed = json.loads(raw.get("result") or "")
            structured = parsed if isinstance(parsed, dict) else None
        except ValueError:
            structured = None
    return AgentResult(
        text=str(raw.get("result") or ""),
        structured=structured,
        cost_usd=float(raw.get("total_cost_usd") or 0.0),
        duration_ms=int(raw.get("duration_ms") or 0),
        turns=int(raw.get("num_turns") or 0),
        denials=[_denial_text(d) for d in raw.get("permission_denials") or [] if isinstance(d, dict)],
        session_id=str(raw.get("session_id") or ""),
    )
