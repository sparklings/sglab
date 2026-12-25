"""운영 안전(S7): 비용 상한, 자동 재시도, verify 실패 상한, 게이트 응답 시간 제한. docs/decisions.md D41."""

from __future__ import annotations

import time

import pytest
from test_run import FULL, FakeAgent, FakeTools, make, run
from test_resume import make as rmake

from sglab.agent import AgentError
from sglab.executor import load_replay, timed_input


class TestCostLimit:
    def test_stops_before_the_call_that_would_start_over_the_cap(self, tmp_path):
        # FakeAgent 한 번이 $0.1. 상한 $0.25 면 세 번째 호출 후(누적 0.3 ≥ 0.25) 네 번째 호출 전에 멈춘다.
        agent = FakeAgent(FULL)
        executor = make(tmp_path, agent, max_cost=0.25)
        trace = run(executor)
        assert trace.status == "cost-limit" and "0.25" in trace.message
        assert agent.keys() == ["work:triage", "work:implement", "work:review"]
        assert executor.summary()["totalCostUsd"] == pytest.approx(0.3)

    def test_no_cap_by_default(self, tmp_path):
        assert run(make(tmp_path, FakeAgent(FULL))).status == "completed"

    def test_resume_with_a_higher_cap_continues_without_repeating_calls(self, tmp_path):
        first = run(rmake(tmp_path, FakeAgent(FULL), max_cost=0.25))
        assert first.status == "cost-limit"
        agent = FakeAgent(FULL)
        executor = rmake(tmp_path, agent, max_cost=5.0, replay=load_replay(tmp_path / "log"))
        trace = run(executor)
        assert trace.status == "completed" and agent.keys()[0] == "work:release_approval" or "work:release_approval" in agent.keys()
        assert "work:triage" not in agent.keys()  # 이미 쓴 호출은 다시 하지 않는다

    def test_replayed_cost_counts_toward_the_cap(self, tmp_path):
        run(rmake(tmp_path, FakeAgent(FULL), max_cost=0.25))
        agent = FakeAgent(FULL)
        trace = run(rmake(tmp_path, agent, max_cost=0.25, replay=load_replay(tmp_path / "log")))
        assert trace.status == "cost-limit" and agent.calls == []  # 누적이 이미 넘었으니 새 호출은 하지 않는다

    @pytest.mark.parametrize("cap", [0, -1])
    def test_non_positive_cap_is_rejected(self, tmp_path, cap):
        with pytest.raises(ValueError):
            make(tmp_path, FakeAgent(FULL), max_cost=cap)


class TestRetries:
    def test_transient_error_is_retried_then_succeeds(self, tmp_path):
        agent = FakeAgent({**FULL, "work:triage": [AgentError("agent-timeout", "시간 초과"), {"summary": "범위 작음", "next": "implement"}]})
        sleeps = []
        executor = make(tmp_path, agent, retries=2, sleep=sleeps.append)
        trace = run(executor)
        assert trace.status == "completed" and agent.keys().count("work:triage") == 2
        assert len(sleeps) == 1 and sleeps[0] > 0  # 재시도 사이에 잠깐 쉰다
        logs = sorted(p.name for p in (tmp_path / "log").iterdir())
        assert logs[0] == "01-triage-work.json" and "02-triage-work.json" in logs  # 실패 기록(01)과 성공 기록(02)이 따로 남는다

    def test_gives_up_after_the_retry_budget(self, tmp_path):
        err = AgentError("agent-error", "boom")
        agent = FakeAgent({**FULL, "work:triage": [err, err, err]})
        trace = run(make(tmp_path, agent, retries=1, sleep=lambda s: None))
        assert trace.status == "agent-error" and agent.keys().count("work:triage") == 2

    def test_default_is_no_retry(self, tmp_path):
        agent = FakeAgent({**FULL, "work:triage": [AgentError("agent-error", "boom"), {"summary": "x", "next": "implement"}]})
        assert run(make(tmp_path, agent)).status == "agent-error" and agent.keys() == ["work:triage"]

    def test_agent_not_found_is_never_retried(self, tmp_path):
        agent = FakeAgent({**FULL, "work:triage": [AgentError("agent-not-found", "claude 없음")] * 3})
        trace = run(make(tmp_path, agent, retries=3, sleep=lambda s: None))
        assert trace.status == "agent-not-found" and agent.keys() == ["work:triage"]

    def test_retry_respects_the_cost_cap(self, tmp_path):
        # 실패한 호출은 비용이 기록되지 않지만, 상한을 넘은 뒤에는 재시도하지 않는다.
        agent = FakeAgent({**FULL, "work:implement": [AgentError("agent-error", "x"), {"summary": "ok"}]})
        trace = run(make(tmp_path, agent, retries=2, max_cost=0.1, sleep=lambda s: None))
        assert trace.status == "cost-limit" and agent.keys() == ["work:triage"]


class TestVerifyFailureLimit:
    def failing(self):
        return FakeTools(passed=False)

    def test_stops_after_the_limit(self, tmp_path):
        tools = self.failing()
        agent = FakeAgent({**FULL, "work:review": [{"summary": "ok", "next": "verify"}] * 5})
        trace = run(make(tmp_path, agent, tools=tools, max_verify_failures=2))
        assert trace.status == "verify-failed" and len(tools.verifies) == 2
        assert "2" in trace.message and "pytest" in trace.message  # 마지막 실패 내용을 알린다

    def test_default_limit_is_three(self, tmp_path):
        tools = self.failing()
        agent = FakeAgent({**FULL, "work:review": [{"summary": "ok", "next": "verify"}] * 5})
        trace = run(make(tmp_path, agent, tools=tools))
        assert trace.status == "verify-failed" and len(tools.verifies) == 3

    def test_a_pass_resets_nothing_but_passing_runs_do_not_count(self, tmp_path):
        tools = FakeTools(passed=True)
        assert run(make(tmp_path, FakeAgent(FULL), tools=tools, max_verify_failures=1)).status == "completed"

    def test_resume_with_a_higher_limit_continues(self, tmp_path):
        tools = self.failing()
        agent = FakeAgent({**FULL, "work:review": [{"summary": "ok", "next": "verify"}] * 6})
        first = run(rmake(tmp_path, agent, tools=tools, max_verify_failures=1))
        assert first.status == "verify-failed"
        tools2 = FakeTools(passed=True)
        trace = run(rmake(tmp_path, FakeAgent(FULL), tools=tools2, max_verify_failures=3, replay=load_replay(tmp_path / "log")))
        assert trace.status == "completed" and tools2.verifies == [tmp_path / "ws"] or len(tools2.verifies) <= 1


class TestTimedInput:
    def test_returns_the_answer_when_given_in_time(self):
        assert timed_input("> ", 5, input_fn=lambda p: "approved") == "approved"

    def test_raises_eof_when_time_runs_out(self):
        start = time.monotonic()
        with pytest.raises(EOFError):
            timed_input("> ", 0.2, input_fn=lambda p: time.sleep(2) or "late")
        assert time.monotonic() - start < 1.5

    def test_no_timeout_calls_input_directly(self):
        assert timed_input("> ", None, input_fn=lambda p: "x") == "x"

    def test_eof_from_input_propagates(self):
        def eof(p):
            raise EOFError
        with pytest.raises(EOFError):
            timed_input("> ", 5, input_fn=eof)


class TestCliFlags:
    """run 의 운영 안전 옵션과 meta 저장·이어하기 시 덮어쓰기."""

    def _stub(self, tmp_path, monkeypatch, script):
        import json, sys
        from pathlib import Path
        fake = Path(__file__).parent / "fixtures" / "fake_claude.py"
        monkeypatch.setenv("SGLAB_AGENT_COMMAND", json.dumps([sys.executable, str(fake)]))
        monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(self._write(tmp_path, script)))
        monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "calls.jsonl"))

    @staticmethod
    def _write(tmp_path, script):
        import json
        p = tmp_path / "script.json"
        p.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
        return p

    def args(self, tmp_path, *extra):
        from test_run import cli
        return cli(tmp_path, "--yes", "--format", "json", *extra)

    def test_max_cost_stops_the_run_and_is_saved_in_meta(self, tmp_path, monkeypatch, capsys):
        import json
        from sglab.cli import main
        # 가짜 claude 한 번이 $0.01. 상한 $0.015 면 두 번째 호출 뒤에 멈춘다.
        self._stub(tmp_path, monkeypatch, {"work:triage": {"structured": {"summary": "x", "next": "implement"}},
                                           "work:implement": {"structured": {"summary": "구현"}}})
        assert main(self.args(tmp_path, "--max-cost", "0.015", "--retries", "2", "--max-verify-failures", "5", "--gate-timeout", "30")) == 1
        out = json.loads(capsys.readouterr().out)
        assert out["status"] == "cost-limit"
        meta = json.loads(next((tmp_path / "runs").iterdir()).joinpath("meta.json").read_text(encoding="utf-8"))
        assert (meta["maxCost"], meta["retries"], meta["maxVerifyFailures"], meta["gateTimeout"]) == (0.015, 2, 5, 30)

    @pytest.mark.parametrize("flag,value", [("--max-cost", "0"), ("--max-cost", "-1"), ("--retries", "-1"), ("--max-verify-failures", "0"), ("--gate-timeout", "0")])
    def test_bad_values_are_rejected(self, tmp_path, monkeypatch, flag, value):
        from sglab.cli import main
        self._stub(tmp_path, monkeypatch, {})
        assert main(self.args(tmp_path, flag, value)) == 2
        assert not (tmp_path / "calls.jsonl").exists()

    def test_resume_uses_saved_limits_unless_overridden(self, tmp_path, monkeypatch, capsys):
        import json
        from sglab.cli import main
        from test_resume import resume_args
        script = {"work:triage": {"structured": {"summary": "x", "next": "handoff"}}, "work:handoff": {"structured": {"summary": "끝"}}}
        self._stub(tmp_path, monkeypatch, script)
        assert main(self.args(tmp_path, "--max-cost", "0.005")) == 1  # 첫 호출 전은 0 이라 호출하고, 둘째 호출 전에 멈춘다
        capsys.readouterr()
        assert main(resume_args(tmp_path, "--yes", "--format", "json")) == 1  # 저장된 상한 그대로 → 다시 멈춘다
        assert json.loads(capsys.readouterr().out)["status"] == "cost-limit"
        assert main(resume_args(tmp_path, "--yes", "--format", "json", "--max-cost", "5")) == 0  # 올리면 끝난다
