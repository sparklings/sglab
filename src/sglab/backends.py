"""에이전트 백엔드 분기. (docs/decisions.md D51)

stage 를 실제로 수행하는 코딩 에이전트를 이름으로 고른다. 모든 백엔드는 같은 모양의 호출 함수이며
(`call_agent` 와 같은 인자, 결과는 `AgentResult`) 기록·이어하기 재생은 백엔드와 무관하다.
`claude`(Claude Code CLI)와 `opencode`(D53). 호환 프록시(FreeLLMAPI 등)는 claude 백엔드에 환경 변수(`AgentConfig.env`)만 바꿔 쓴다.
다른 코딩 에이전트는 이 표에 함수를 추가해 붙인다.
"""

from __future__ import annotations

from collections.abc import Callable

from .agent import AgentConfig, AgentError, AgentResult, call_agent
from .opencode import call_opencode

BackendFn = Callable[..., AgentResult]
BACKENDS: dict[str, BackendFn] = {"claude": call_agent, "opencode": call_opencode}


def call_backend(
    cfg: AgentConfig, prompt: str, *, tools: tuple[str, ...], schema: dict, system_prompt: str = "", permission_mode: str | None = None
) -> AgentResult:
    fn = BACKENDS.get(cfg.backend)
    if fn is None:
        raise AgentError("agent-error", f"알 수 없는 백엔드입니다: {cfg.backend!r} (가능: {', '.join(sorted(BACKENDS))})")
    return fn(cfg, prompt, tools=tools, schema=schema, system_prompt=system_prompt, permission_mode=permission_mode)
