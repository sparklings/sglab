"""백엔드 분기와 호출 환경(D51): 백엔드 이름으로 호출 함수를 고르고, 설정의 환경 변수를 자식 프로세스에만 넘기며,
금액을 신뢰할 수 없는 백엔드(무료 모델 등)의 금액을 `free` 로 표시한다.

대상: sglab.backends(call_backend, BACKENDS), sglab.agent(AgentConfig.env·cost_mode), executor 기록.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from sglab.agent import READ_TOOLS, AgentConfig, AgentError, AgentResult, call_agent
from sglab.backends import BACKENDS, call_backend

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_claude.py"
SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}


def config(tmp_path, **kw) -> AgentConfig:
    return AgentConfig(workdir=tmp_path / "ws", command=(sys.executable, str(FAKE)), **kw)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    log = tmp_path / "calls.jsonl"

    def install(script: dict) -> Path:
        path = tmp_path / "script.json"
        path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
        monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(path))
        monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
        monkeypatch.setenv("FAKE_CLAUDE_ENV", "ANTHROPIC_BASE_URL,ANTHROPIC_AUTH_TOKEN")
        return log

    return install


def calls(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


class TestDispatch:
    def test_claude_is_the_default_backend(self):
        assert AgentConfig(workdir=Path("w")).backend == "claude" and BACKENDS["claude"] is call_agent

    def test_unknown_backend_is_an_agent_error(self, tmp_path):
        with pytest.raises(AgentError, match="알 수 없는 백엔드") as err:
            call_backend(config(tmp_path, backend="nope"), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.status == "agent-error"

    def test_dispatches_by_config_backend(self, tmp_path, monkeypatch):
        seen = []

        def other(cfg, prompt, **kw):
            seen.append((cfg.backend, prompt))
            return AgentResult(text="", structured={"summary": "x"}, cost_usd=0, duration_ms=0, turns=0)

        monkeypatch.setitem(BACKENDS, "other", other)
        call_backend(config(tmp_path, backend="other"), "안녕", tools=READ_TOOLS, schema=SCHEMA)
        assert seen == [("other", "안녕")]


class TestEnv:
    def test_extra_env_reaches_only_the_child(self, tmp_path, fake, monkeypatch):
        log = fake({"work:triage": {}})
        monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
        cfg = config(tmp_path, env={"ANTHROPIC_BASE_URL": "http://127.0.0.1:1", "ANTHROPIC_AUTH_TOKEN": "비밀값-테스트"})
        call_backend(cfg, "# 현재 단계: triage", tools=READ_TOOLS, schema=SCHEMA)
        (call,) = calls(log)
        assert call["env"] == {"ANTHROPIC_BASE_URL": "http://127.0.0.1:1", "ANTHROPIC_AUTH_TOKEN": "비밀값-테스트"}
        assert "ANTHROPIC_AUTH_TOKEN" not in os.environ  # 부모 프로세스 환경은 바뀌지 않는다

    def test_config_repr_does_not_leak_env_values(self, tmp_path):
        assert "비밀값-테스트" not in repr(config(tmp_path, env={"ANTHROPIC_AUTH_TOKEN": "비밀값-테스트"}))


class TestCostMode:
    def test_reported_keeps_claude_amount(self, tmp_path, fake):
        fake({"work:triage": {"cost": 0.02}})
        r = call_backend(config(tmp_path), "# 현재 단계: triage", tools=READ_TOOLS, schema=SCHEMA)
        assert r.cost_usd == 0.02 and r.cost_basis == "list" and r.list_cost_usd == 0.0

    def test_free_zeroes_the_amount_but_keeps_the_list_estimate(self, tmp_path, fake):
        fake({"work:triage": {"cost": 0.02}})
        r = call_backend(config(tmp_path, cost_mode="free"), "# 현재 단계: triage", tools=READ_TOOLS, schema=SCHEMA)
        assert r.cost_usd == 0.0 and r.cost_basis == "free" and r.list_cost_usd == 0.02
        assert r.models[0]["costUsd"] == 0.0 and r.models[0]["costBasis"] == "free" and r.models[0]["listCostUsd"] == 0.02
