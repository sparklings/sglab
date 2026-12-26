"""claude 가 돌려주는 사용량·비용·활동 기록을 정규화한다. (docs/decisions.md D49, D50)

- `normalize_usage`/`normalize_models`: 토큰을 종류별로, 모델별로 나눠 담는다. 금액의 성격(`costBasis`)도 함께 보관한다.
  `costBasis: list` 는 **정가로 환산한 추정치**이며 실제로 청구된 금액이 아니다(호환 프록시·무료 모델에서는 특히 그렇다).
- `condense_trace`: `--output-format stream-json` 이벤트를 화면에 보일 만큼만 줄인다(사고·도구 호출·도구 결과·발화).
  비밀이 섞일 수 있는 도구 결과는 길이를 제한하며, 이 기록은 사용자 PC 의 로그 폴더에만 남는다.
"""

from __future__ import annotations

import json
from typing import Any

MAX_EVENTS = 400
_LIMIT = {"thinking": 2000, "text": 2000, "tool": 1000, "result": 1500}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def normalize_usage(raw: dict | None) -> dict:
    """result 의 `usage` 를 우리 필드로 옮긴다. 없는 값은 0."""
    u = raw if isinstance(raw, dict) else {}
    details = u.get("output_tokens_details") if isinstance(u.get("output_tokens_details"), dict) else {}
    server = u.get("server_tool_use") if isinstance(u.get("server_tool_use"), dict) else {}
    return {
        "inputTokens": _int(u.get("input_tokens")),
        "outputTokens": _int(u.get("output_tokens")),
        "cacheReadTokens": _int(u.get("cache_read_input_tokens")),
        "cacheCreationTokens": _int(u.get("cache_creation_input_tokens")),
        "thinkingTokens": _int(details.get("thinking_tokens")),
        "webSearchRequests": _int(server.get("web_search_requests")),
        "webFetchRequests": _int(server.get("web_fetch_requests")),
    }


def normalize_models(raw: dict | None) -> list[dict]:
    """result 의 `modelUsage`(모델 이름 → 수치)를 모델별 목록으로."""
    out = []
    for name, m in (raw or {}).items():
        if not isinstance(m, dict):
            continue
        out.append({
            "model": str(name),
            "inputTokens": _int(m.get("inputTokens")),
            "outputTokens": _int(m.get("outputTokens")),
            "cacheReadTokens": _int(m.get("cacheReadInputTokens")),
            "cacheCreationTokens": _int(m.get("cacheCreationInputTokens")),
            "thinkingTokens": _int(m.get("thinkingTokens")),
            "costUsd": float(m.get("costUSD") or 0.0),
            "costBasis": str(m.get("costBasis") or "unknown"),
            "provider": str(m.get("provider") or ""),
            "contextWindow": _int(m.get("contextWindow")),
        })
    return out


def cost_basis(models: list[dict]) -> str:
    """호출 전체의 금액 성격. 모델이 하나도 없으면 unknown, 섞여 있으면 mixed."""
    kinds = {m["costBasis"] for m in models}
    if not kinds:
        return "unknown"
    return kinds.pop() if len(kinds) == 1 else "mixed"


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + f"…({len(text) - limit}자 생략)"


def _tool_result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # [{"type":"text","text":...}]
        return "\n".join(str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in content)
    return json.dumps(content, ensure_ascii=False) if content is not None else ""


def condense_trace(events: list[dict]) -> list[dict]:
    """stream-json 이벤트에서 assistant/user 메시지의 내용 조각만 뽑아 순서대로 줄인다."""
    out: list[dict] = []
    omitted = 0
    for ev in events:
        msg = ev.get("message") if isinstance(ev, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if ev.get("type") not in ("assistant", "user") or not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            kind = part.get("type")
            if kind == "thinking" and part.get("thinking"):
                item = {"kind": "thinking", "text": _cut(str(part["thinking"]), _LIMIT["thinking"])}
            elif kind == "text" and part.get("text"):
                item = {"kind": "text", "text": _cut(str(part["text"]), _LIMIT["text"])}
            elif kind == "tool_use":
                item = {"kind": "tool", "id": str(part.get("id", "")), "name": str(part.get("name", "?")),
                        "input": _cut(json.dumps(part.get("input"), ensure_ascii=False), _LIMIT["tool"])}
            elif kind == "tool_result":
                item = {"kind": "result", "id": str(part.get("tool_use_id", "")), "error": bool(part.get("is_error")),
                        "text": _cut(_tool_result_text(part.get("content")), _LIMIT["result"])}
            else:
                continue
            if len(out) >= MAX_EVENTS:
                omitted += 1
            else:
                out.append(item)
    if omitted:
        out.append({"kind": "note", "text": f"이벤트 {omitted}개 생략(상한 {MAX_EVENTS}개)"})
    return out


def opencode_trace(events: list[dict]) -> list[dict]:
    """`opencode run --format json` 이벤트(text, tool_use, reasoning 등)를 `condense_trace` 와 같은 모양으로 줄인다(D53)."""
    out: list[dict] = []
    for ev in events:
        part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
        kind = ev.get("type")
        if kind == "text" and part.get("text"):
            out.append({"kind": "text", "text": _cut(str(part["text"]), _LIMIT["text"])})
        elif kind in ("reasoning", "thinking") and part.get("text"):
            out.append({"kind": "thinking", "text": _cut(str(part["text"]), _LIMIT["thinking"])})
        elif kind == "tool_use":
            st = part.get("state") if isinstance(part.get("state"), dict) else {}
            pid = str(part.get("partID") or part.get("id") or "")
            out.append({"kind": "tool", "id": pid, "name": str(part.get("tool", "?")),
                        "input": _cut(json.dumps(st.get("input"), ensure_ascii=False), _LIMIT["tool"])})
            failed = st.get("status") == "error"
            body = st.get("error") if failed and st.get("error") else st.get("output")
            out.append({"kind": "result", "id": pid, "error": failed, "text": _cut(_tool_result_text(body), _LIMIT["result"])})
        if len(out) >= MAX_EVENTS:
            out = out[:MAX_EVENTS]
            out.append({"kind": "note", "text": f"이벤트가 많아 {MAX_EVENTS}개까지만 남겼습니다"})
            break
    return out


def opencode_usage(events: list[dict]) -> tuple[dict, float, int, str]:
    """step_finish 이벤트의 토큰·금액을 합친다. (usage, cost, 단계 수, 마지막 종료 사유)."""
    usage = normalize_usage(None)
    cost, steps, reason = 0.0, 0, ""
    for ev in events:
        part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
        if ev.get("type") != "step_finish":
            continue
        steps += 1
        reason = str(part.get("reason") or reason)
        cost += float(part.get("cost") or 0.0)
        t = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
        cache = t.get("cache") if isinstance(t.get("cache"), dict) else {}
        usage["inputTokens"] += _int(t.get("input"))
        usage["outputTokens"] += _int(t.get("output"))
        usage["thinkingTokens"] += _int(t.get("reasoning"))
        usage["cacheReadTokens"] += _int(cache.get("read"))
        usage["cacheCreationTokens"] += _int(cache.get("write"))
    return usage, cost, steps, reason
