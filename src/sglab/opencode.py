"""opencode 백엔드: `opencode run --format json` 을 stage 마다 한 번 실행한다. (docs/decisions.md D53)

안전장치는 opencode 의 **권한 규칙**으로 건다(실측, opencode 2.6.7). 규칙이 강제하는 동작:
- 전체 거부(`*`) 뒤 역할에 필요한 것만 허용한다. 거부된 도구는 목록에서 사라지거나 호출 시 `Permission denied` 가 된다.
- 작업 폴더 밖 읽기·쓰기는 `external_directory` 규칙으로 막힌다. 허용 목록 밖 셸 명령과 `&&` 로 이은 명령도 막힌다.
- 코드 실행 모드(`execute`), 서브에이전트, 웹 도구는 전체 거부로 사라진다.

설정은 호출마다 환경 변수로 격리한다(`XDG_*` 를 sglab 전용 폴더로, `OPENCODE_CONFIG_CONTENT`, `OPENCODE_DISABLE_PROJECT_CONFIG`).
사용자 전역 설정(지시문·플러그인)과 작업 폴더 안의 `opencode.json`(에이전트가 쓸 수 있다)은 권한을 바꾸지 못한다.
`--standalone` 으로 전용 서버를 띄운다(배경 서비스는 전역 설정을 따른다). 원격 `--server` 는 권한이 서버 쪽 설정을 따르고
결과물이 원격에 생기므로 지원하지 않는다.

opencode 에는 `--json-schema` 가 없어서 마지막 응답을 JSON 으로 쓰게 지시하고 파싱한다. 형식이 틀리면 같은 세션에서 한 번 고쳐 쓰게 한다.
격리(샌드박스)는 아니다. 에이전트는 사용자 계정 권한으로 도는 프로세스이며, 위 제한은 도구 수준의 통제다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .agent import _MAX_SYSTEM_PROMPT, AgentConfig, AgentError, AgentResult, _kill_tree, bash_allow_for
from .trace import cost_basis, opencode_trace, opencode_usage

PROVIDER_ID = "sglab"
KEY_ENV = "SGLAB_OPENCODE_API_KEY"  # 프로필의 키 환경 변수 값을 자식 프로세스에 넘길 때 쓰는 고정 이름
_READ_ACTIONS = ("read", "glob", "grep", "list")
_BASH = "Bash("


def state_dir(cfg: AgentConfig) -> Path:
    """opencode 가 설정·데이터·상태를 두는 sglab 전용 폴더(작업 폴더 밖, git 제외)."""
    return (cfg.state_dir or Path(".sglab") / "opencode").resolve()


def permission_rules(cfg: AgentConfig, tools: tuple[str, ...], permission_mode: str | None) -> list[dict]:
    """역할의 도구·셸 허용 목록을 opencode 권한 규칙으로 옮긴다. 맨 앞의 전체 거부가 기본값이다."""
    read_only = (permission_mode or cfg.permission_mode) == "plan"
    rules = [{"action": "*", "resource": "*", "effect": "deny"}]
    if any(t in tools for t in ("Read", "Grep", "Glob")):
        rules += [{"action": a, "resource": "*", "effect": "allow"} for a in _READ_ACTIONS]
    if not read_only:
        if "Edit" in tools or "Write" in tools:
            rules.append({"action": "edit", "resource": "*", "effect": "allow"})
        for pattern in bash_allow_for(cfg, tools):
            if pattern.startswith(_BASH) and pattern.endswith(")"):
                rules.append({"action": "shell", "resource": pattern[len(_BASH):-1], "effect": "allow"})
    return rules


def model_ref(cfg: AgentConfig) -> str:
    """`-m` 값. 주소를 쓰는 프로필은 sglab 이 정의한 제공자 아래의 모델, 아니면 사용자가 `제공자/모델` 로 적은 값."""
    if not cfg.model:
        raise AgentError("agent-error", "opencode 는 모델이 필요합니다(프로필의 model).")
    return f"{PROVIDER_ID}/{cfg.model}" if cfg.base_url else cfg.model


def build_config(cfg: AgentConfig, rules: list[dict]) -> dict:
    conf: dict[str, Any] = {"permissions": rules, "autoupdate": False, "share": "disabled", "snapshot": False}
    if cfg.base_url:  # 호환 서버를 sglab 전용 제공자로 정의한다. 키는 환경 변수 이름으로만 가리킨다.
        conf["providers"] = {PROVIDER_ID: {
            "name": "sglab", "env": [KEY_ENV], "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": cfg.base_url},
            "models": {cfg.model: {"name": cfg.model, "limit": {"context": 128000, "output": 8192}}},
        }}
        conf["model"] = model_ref(cfg)
    return conf


def build_env(cfg: AgentConfig, conf: dict) -> dict[str, str]:
    env = {**os.environ, **cfg.env}
    env.update({"OPENCODE_CONFIG_CONTENT": json.dumps(conf, ensure_ascii=False), "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
                "OPENCODE_DISABLE_AUTOUPDATE": "1"})
    if cfg.base_url:  # 호환 서버: 사용자 전역 설정을 쓰지 않고 sglab 전용 폴더로 격리한다
        root = state_dir(cfg)
        for name, var in (("config", "XDG_CONFIG_HOME"), ("data", "XDG_DATA_HOME"), ("state", "XDG_STATE_HOME")):
            (root / name).mkdir(parents=True, exist_ok=True)
            env[var] = str(root / name)
        env["OPENCODE_DISABLE_MODELS_FETCH"] = "1"
    return env


def build_command(cfg: AgentConfig, session: str | None = None) -> list[str]:
    exe = shutil.which(cfg.command[0]) or cfg.command[0]
    cmd = [exe, *cfg.command[1:], "run", "--format", "json", "--standalone", "--auto", "--archived", "--agent", "build", "-m", model_ref(cfg)]
    if session:
        cmd += ["-s", session]
    return cmd


def format_instruction(schema: dict) -> str:
    return ("\n\n# 응답 형식(필수)\n작업을 마친 **마지막 응답**은 아래 JSON 스키마를 따르는 JSON 객체 하나만 ```json 코드 블록으로 쓴다. "
            "그 밖의 설명은 쓰지 않는다.\n```json\n" + json.dumps(schema, ensure_ascii=False, indent=1) + "\n```")


def extract_json(text: str) -> dict | None:
    """마지막 응답에서 JSON 객체를 꺼낸다: ```json 블록 → 본문 전체 → 마지막으로 파싱되는 `{...}`."""
    candidates: list[str] = []
    parts = text.split("```")
    for i in range(1, len(parts), 2):  # 홀수 칸이 코드 블록 안쪽
        body = parts[i]
        body = body[body.index("\n") + 1:] if "\n" in body else body
        candidates.append(body.strip())
    candidates.append(text.strip())
    dec = json.JSONDecoder()
    for cand in reversed(candidates):
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        found, i = None, 0  # 왼쪽부터 최상위 객체를 찾고(안쪽 객체는 건너뛴다) 마지막 것을 쓴다
        while (j := cand.find("{", i)) >= 0:
            try:
                obj, end = dec.raw_decode(cand[j:])
            except ValueError:
                i = j + 1
                continue
            if isinstance(obj, dict):
                found = obj
            i = j + end
        if found is not None:
            return found
    return None


def _missing(obj: dict, schema: dict) -> list[str]:
    return [k for k in schema.get("required", []) if k not in obj]


def _denial(ev: dict) -> str | None:
    part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
    st = part.get("state") if isinstance(part.get("state"), dict) else {}
    if ev.get("type") == "tool_use" and st.get("status") == "error" and "Permission denied" in str(st.get("error") or st.get("output") or ""):
        inp = st.get("input") if isinstance(st.get("input"), dict) else {}
        detail = inp.get("command") or inp.get("path") or inp.get("filePath") or inp.get("pattern") or ""
        return f"{part.get('tool', '?')} {detail}".strip()
    return None


def _json_events(out: str) -> list[dict]:
    events = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                events.append(obj)
    return events


def _run_once(cfg: AgentConfig, cmd: list[str], env: dict[str, str], message: str, deadline: float) -> list[dict]:
    cfg.workdir.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cfg.workdir, env=env)
    except FileNotFoundError as err:
        raise AgentError("agent-not-found", f"에이전트 명령을 찾을 수 없습니다: {cfg.command[0]}") from err
    remaining = max(1.0, deadline - time.monotonic())
    try:
        out_b, err_b = proc.communicate(message.encode("utf-8"), timeout=remaining)
    except subprocess.TimeoutExpired as err:
        _kill_tree(proc)
        try:
            partial, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            partial = b""
        fail = AgentError("agent-timeout", f"stage 타임아웃({cfg.timeout_s}초)을 넘겨 에이전트를 종료했습니다.")
        fail.events = _json_events((partial or b"").decode("utf-8", errors="replace"))  # 실패 비용 집계용(D59)
        raise fail from err
    except KeyboardInterrupt:
        _kill_tree(proc)
        raise
    out, err_text = out_b.decode("utf-8", errors="replace"), err_b.decode("utf-8", errors="replace")
    events = _json_events(out)

    def fail(msg: str) -> AgentError:
        err = AgentError("agent-error", msg)
        err.events = events
        return err

    if proc.returncode != 0:
        raise fail(f"에이전트가 종료 코드 {proc.returncode} 로 끝났습니다: {(err_text or out)[-500:].strip()}")
    for ev in events:
        if ev.get("type") == "error":
            raise fail(f"에이전트가 오류를 보고했습니다: {json.dumps(ev.get('error') or ev, ensure_ascii=False)[:500]}")
    if not events:
        raise AgentError("agent-error", f"에이전트 출력이 JSON 이 아닙니다: {(out or err_text)[:300].strip()}")
    return events


def _with_cost(cfg: AgentConfig, err: AgentError, events: list[dict]) -> AgentError:
    """실패한 호출에 지금까지 쓴 토큰·금액을 붙인다(D59). 단계 보고(step_finish)가 하나도 없으면 금액은 알 수 없음(None)."""
    if events:
        usage, cost, steps, _ = opencode_usage(events)
        err.usage = usage
        if steps:
            err.cost_usd = 0.0 if cfg.cost_mode == "free" else cost
    return err


def call_opencode(
    cfg: AgentConfig, prompt: str, *, tools: tuple[str, ...], schema: dict, system_prompt: str = "", permission_mode: str | None = None
) -> AgentResult:
    if len(system_prompt) > _MAX_SYSTEM_PROMPT:
        raise AgentError("agent-error", f"시스템 프롬프트가 너무 깁니다({len(system_prompt)}자). worker 나 skill 본문을 줄이세요.")
    rules = permission_rules(cfg, tools, permission_mode)
    env = build_env(cfg, build_config(cfg, rules))
    message = (f"# 지침\n{system_prompt}\n\n---\n\n" if system_prompt else "") + prompt + format_instruction(schema)
    started = time.monotonic()
    deadline = started + cfg.timeout_s
    all_events: list[dict] = []
    structured: dict | None = None
    text = ""
    session = ""
    for attempt in range(2):  # 형식이 틀리면 같은 세션에서 한 번 고쳐 쓰게 한다
        try:
            events = _run_once(cfg, build_command(cfg, session or None), env, message, deadline)
        except AgentError as err:
            raise _with_cost(cfg, err, all_events + list(getattr(err, "events", []))) from err
        all_events += events
        session = next((str(e["sessionID"]) for e in events if e.get("sessionID")), session)
        texts = [str((e.get("part") or {}).get("text") or "") for e in events if e.get("type") == "text"]
        text = texts[-1] if texts else ""
        structured = extract_json(text)
        if structured is not None and not _missing(structured, schema):
            break
        if attempt == 0 and session:
            why = "JSON 객체를 찾지 못했습니다" if structured is None else f"필수 항목이 없습니다: {', '.join(_missing(structured, schema))}"
            message = f"직전 응답이 형식에 맞지 않습니다({why}). 같은 결과를 지정한 JSON 스키마에 맞는 JSON 객체 하나만 ```json 코드 블록으로 다시 출력하세요."
            continue
        raise _with_cost(cfg, AgentError("agent-error", "에이전트의 마지막 응답이 요구한 JSON 형식이 아닙니다: " + (text[:300].strip() or "(빈 응답)")), all_events)
    usage, cost, steps, reason = opencode_usage(all_events)
    model = model_ref(cfg)
    free = cfg.cost_mode == "free"
    models = [{"model": model, "inputTokens": usage["inputTokens"], "outputTokens": usage["outputTokens"], "cacheReadTokens": usage["cacheReadTokens"],
               "cacheCreationTokens": usage["cacheCreationTokens"], "thinkingTokens": usage["thinkingTokens"], "costUsd": 0.0 if free else cost,
               "costBasis": "free" if free else ("reported" if cost > 0 else "unknown"), "provider": model.split("/", 1)[0] if "/" in model else "",
               "contextWindow": 0, **({"listCostUsd": cost} if free else {})}]
    return AgentResult(
        text=text, structured=structured, cost_usd=0.0 if free else cost, duration_ms=int((time.monotonic() - started) * 1000), turns=steps,
        denials=[d for d in map(_denial, all_events) if d], session_id=session, usage=usage, models=models,
        cost_basis=cost_basis(models), stop_reason=reason, trace=opencode_trace(all_events),
        list_cost_usd=cost if free else 0.0,
    )
