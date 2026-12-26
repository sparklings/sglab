"""실패한 호출의 비용 집계와 상한 초과 표시(P2, D59)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from test_resume import make as rmake
from test_run import FULL, FakeAgent, make, run

from sglab.agent import AgentConfig, AgentError, call_agent
from sglab.executor import load_replay

FAKE = Path(__file__).parent / "fixtures" / "fake_claude.py"


def failing(status="agent-error", cost=None, usage=None):
    return AgentError(status, "실패", cost_usd=cost, usage=usage)


def logs(tmp_path):
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "log").glob("*.json") if p.name[0].isdigit()}


class TestKnownFailureCost:
    def test_known_cost_of_a_failed_call_is_added(self, tmp_path):
        script = {**FULL, "work:implement": [failing(cost=0.07, usage={"inputTokens": 50}), {"summary": "구현"}]}
        executor = make(tmp_path, FakeAgent(script), retries=1, sleep=lambda s: None)
        assert run(executor).status == "completed"
        s = executor.summary()
        assert s["totalCostUsd"] == pytest.approx(0.6 + 0.07)  # 성공 호출 6건 + 실패 호출
        assert s["failedCalls"]["count"] == 1 and s["failedCalls"]["knownCostUsd"] == pytest.approx(0.07)
        assert s["failedCalls"]["unknownCostCalls"] == 0 and s["failedCalls"]["usage"] == {"inputTokens": 50}

    def test_error_log_records_cost_and_usage(self, tmp_path):
        script = {**FULL, "work:implement": [failing(cost=0.07, usage={"inputTokens": 50}), {"summary": "구현"}]}
        run(make(tmp_path, FakeAgent(script), retries=1, sleep=lambda s: None))
        errs = [d for d in logs(tmp_path).values() if "error" in d]
        assert len(errs) == 1 and errs[0]["costUsd"] == 0.07 and errs[0]["costKnown"] is True
        assert errs[0]["partialUsage"] == {"inputTokens": 50} and "durationMs" in errs[0]

    def test_unknown_cost_is_logged_as_unknown(self, tmp_path):
        script = {**FULL, "work:implement": [failing(), {"summary": "구현"}]}
        run(make(tmp_path, FakeAgent(script), retries=1, sleep=lambda s: None))
        errs = [d for d in logs(tmp_path).values() if "error" in d]
        assert errs[0]["costUsd"] is None and errs[0]["costKnown"] is False


class TestUnknownFailureCost:
    def test_unknown_cost_is_estimated_for_the_limit_not_added_to_total(self, tmp_path):
        # 성공 호출 평균 $0.1. 실패 1건(비용 불명)은 추정 $0.1 로 세어 상한 $0.25 판단에 쓴다.
        script = {**FULL, "work:implement": [failing(), {"summary": "구현"}]}
        agent = FakeAgent(script)
        executor = make(tmp_path, agent, retries=1, max_cost=0.25, sleep=lambda s: None)
        trace = run(executor)
        # triage 0.1 + 실패 추정 0.1 = 0.2 < 0.25 → 재시도 진행 → implement 0.1 → 0.3 추정 ≥ 0.25 → review 전에 멈춤
        assert trace.status == "cost-limit" and "추정" in trace.message
        s = executor.summary()
        assert s["totalCostUsd"] == pytest.approx(0.2)  # 합계에는 알 수 있는 금액만
        assert s["failedCalls"]["unknownCostCalls"] == 1 and s["failedCalls"]["estimatedUnknownCostUsd"] == pytest.approx(0.1)

    def test_known_failure_cost_alone_can_stop_before_a_retry(self, tmp_path):
        script = {**FULL, "work:implement": [failing(cost=0.3), {"summary": "구현"}]}
        agent = FakeAgent(script)
        trace = run(make(tmp_path, agent, retries=1, max_cost=0.25, sleep=lambda s: None))
        assert trace.status == "cost-limit" and agent.keys() == ["work:triage", "work:implement"]  # 재시도 전에 멈춘다


class TestOvershoot:
    def test_message_and_summary_state_the_overshoot(self, tmp_path):
        executor = make(tmp_path, FakeAgent(FULL), max_cost=0.25)
        trace = run(executor)
        assert trace.status == "cost-limit"
        assert "넘겼습니다" in trace.message and "$0.0500" in trace.message
        assert executor.summary()["overshootUsd"] == pytest.approx(0.05)

    def test_no_overshoot_key_when_within_the_cap(self, tmp_path):
        executor = make(tmp_path, FakeAgent(FULL), max_cost=5.0)
        run(executor)
        assert "overshootUsd" not in executor.summary()


class TestTextSummary:
    def test_text_shows_failed_calls_and_overshoot(self, tmp_path):
        script = {**FULL, "work:implement": [failing(), {"summary": "구현"}]}
        trace = run(make(tmp_path, FakeAgent(script), retries=1, max_cost=0.15, sleep=lambda s: None))
        text = trace.format()
        assert "실패한 호출 1회" in text and "추정" in text and "불포함" in text


class TestReplayKeepsFailureCost:
    def test_resume_counts_the_failed_calls_of_the_previous_run(self, tmp_path):
        script = {**FULL, "work:implement": [failing(cost=0.07), failing(cost=0.0, usage={})], "work:triage": FULL["work:triage"]}
        first = rmake(tmp_path, FakeAgent(script), retries=0)
        assert run(first).status == "agent-error"
        replay = load_replay(tmp_path / "log")
        assert replay.failed == [{"costUsd": 0.07, "usage": {}}]
        executor = rmake(tmp_path, FakeAgent(FULL), replay=replay)
        assert run(executor).status == "completed"
        s = executor.summary()
        assert s["failedCalls"]["knownCostUsd"] == pytest.approx(0.07)
        assert s["totalCostUsd"] == pytest.approx(0.6 + 0.07)  # 이전 실행의 실패 비용 포함


class TestCallAgentFailureCost:
    @pytest.fixture
    def script(self, tmp_path, monkeypatch):
        def install(data):
            path = tmp_path / "script.json"
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(path))
        return install

    def cfg(self, tmp_path, **kw):
        return AgentConfig(workdir=tmp_path / "ws", command=(sys.executable, str(FAKE)), **kw)

    def call(self, cfg):
        with pytest.raises(AgentError) as err:
            call_agent(cfg, "# 현재 단계: triage", tools=("Read",), schema={"type": "object"})
        return err.value

    def test_reported_error_keeps_the_reported_cost(self, tmp_path, script):
        script({"work:triage": {"is_error": True, "cost": 0.42}})
        err = self.call(self.cfg(tmp_path))
        assert err.cost_usd == pytest.approx(0.42)

    def test_free_mode_failure_costs_nothing(self, tmp_path, script):
        script({"work:triage": {"is_error": True, "cost": 0.42}})
        assert self.call(self.cfg(tmp_path, cost_mode="free")).cost_usd == 0.0

    def test_timeout_without_a_result_is_unknown_but_keeps_partial_usage(self, tmp_path, script):
        events = [{"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 10, "output_tokens": 5}}},
                  {"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 10, "output_tokens": 7}}},
                  {"type": "assistant", "message": {"id": "m2", "usage": {"input_tokens": 20, "output_tokens": 3}}}]
        stdout = "\n".join(json.dumps(e) for e in events) + "\n"
        script({"work:triage": {"early_stdout": stdout, "sleep": 30}})
        err = self.call(self.cfg(tmp_path, timeout_s=2))
        assert err.status == "agent-timeout" and err.cost_usd is None
        assert err.usage.get("inputTokens") == 30 and err.usage.get("outputTokens") == 10  # id 별 마지막 값만 합친다

    def test_plain_nonzero_exit_is_unknown(self, tmp_path, script):
        script({"work:triage": {"exit": 3, "stderr": "boom"}})
        assert self.call(self.cfg(tmp_path)).cost_usd is None
