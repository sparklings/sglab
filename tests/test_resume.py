"""`sglab run --resume` 와 기록 재생 테스트. docs/decisions.md D31."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from test_run import FACTORY, FULL, ROOT, SHORT, FakeAgent, FakeTools, TestGates, cli, run, stub  # noqa: F401  (stub 은 픽스처)

from sglab.agent import AgentConfig, AgentError
from sglab.cli import _factory_fingerprint, main
from sglab.executor import AgentExecutor, load_replay


def make(tmp_path, agent, *, ask=None, replay=None, tools=None, **kw) -> AgentExecutor:
    tools = tools or FakeTools()
    return AgentExecutor.from_factory(
        FACTORY, config=AgentConfig(workdir=tmp_path / "ws"), request="메모에 태그를 추가해줘",
        log_dir=tmp_path / "log", ask=ask, progress=lambda msg: None, agent=agent, replay=replay,
        gate_answers={"release_signoff": ["approved"]}, verify_fn=tools.verify, release_fn=tools.release, **kw,
    )


def log_names(tmp_path) -> list[str]:
    return sorted(p.name for p in (tmp_path / "log").iterdir())


def eof(prompt):
    raise EOFError


class TestReplay:
    def test_resumes_after_gate_pending_without_repeating_finished_calls(self, tmp_path):
        first = run(make(tmp_path, FakeAgent(TestGates.SPEC_FLOW), ask=eof))
        assert first.status == "gate-pending" and log_names(tmp_path) == ["01-triage-work.json", "02-spec-work.json"]

        agent = FakeAgent(TestGates.SPEC_FLOW)
        executor = make(tmp_path, agent, ask=lambda p: "approved", replay=load_replay(tmp_path / "log"))
        trace = run(executor)
        assert trace.status == "completed"
        assert agent.keys() == ["decide:spec", "work:implement", "work:review", "work:release_approval", "decide:release_approval", "work:handoff"]  # triage·spec 은 다시 부르지 않는다
        assert [s.stage for s in trace.steps] == ["triage", "spec", "implement", "review", "verify", "release_approval", "release", "handoff"]
        assert trace.steps[0].run["replayed"] is True and "replayed" not in trace.steps[2].run
        assert executor.summary() == {"totalCostUsd": 0.8, "agentCalls": 8, "replayedCalls": 2, "newCostUsd": 0.6}
        # 새 기록은 이어서 번호가 붙고, 게이트 응답도 남는다(다음 이어하기에서 재생된다).
        assert "03-spec-gate.json" in log_names(tmp_path) and "04-spec-decide.json" in log_names(tmp_path)
        gate = json.loads((tmp_path / "log" / "03-spec-gate.json").read_text(encoding="utf-8"))
        assert gate["answer"] == "approved" and gate["gate"] == "schema_signoff" and gate["source"] == "human"

    def test_blocked_gate_resumes_with_the_human_instruction(self, tmp_path):
        # 막힘 게이트에서 멈춘 실행을 지시와 함께 이어하면 끝난 triage 는 재사용하고 implement 만 지시를 받아 다시 한다(D58).
        blocked = {**FULL, "work:implement": {"summary": "x", "blocked": "foo 설치 불가"}}
        first = run(make(tmp_path, FakeAgent(blocked), ask=eof))
        assert first.status == "gate-pending"
        agent = FakeAgent({**FULL, "work:implement": {"summary": "대체 구현"}})
        executor = make(tmp_path, agent, replay=load_replay(tmp_path / "log"), ask=lambda p: "표준 라이브러리로")
        trace = run(executor)
        assert trace.status == "completed" and agent.keys()[0] == "work:implement"
        assert "표준 라이브러리로" in agent.calls[0]["prompt"]

    def test_failed_call_is_retried_not_replayed(self, tmp_path):
        first = run(make(tmp_path, FakeAgent({**FULL, "work:implement": AgentError("agent-error", "실패")})))
        assert first.status == "agent-error"
        assert log_names(tmp_path) == ["01-triage-work.json", "02-implement-work.json"]  # 두 번째는 오류 기록

        agent = FakeAgent(FULL)
        executor = make(tmp_path, agent, replay=load_replay(tmp_path / "log"))
        trace = run(executor)
        assert trace.status == "completed" and agent.keys() == ["work:implement", "work:review", "work:release_approval", "decide:release_approval", "work:handoff"]
        assert "03-implement-work.json" in log_names(tmp_path)  # 오류 기록(02)을 덮어쓰지 않는다
        assert executor.summary()["replayedCalls"] == 1 and executor.summary()["totalCostUsd"] == pytest.approx(0.6)

    def test_recorded_gate_answers_are_replayed_without_asking(self, tmp_path):
        flow = {**TestGates.SPEC_FLOW, "work:implement": AgentError("agent-timeout", "시간 초과")}
        first = run(make(tmp_path, FakeAgent(flow), ask=lambda p: "approved"))
        assert first.status == "agent-timeout"

        agent = FakeAgent(TestGates.SPEC_FLOW)
        trace = run(make(tmp_path, agent, ask=lambda p: pytest.fail("기록된 응답이 있으니 묻지 않아야 한다"),
                         replay=load_replay(tmp_path / "log")))
        assert trace.status == "completed" and trace.steps[1].gates == {"schema_signoff": "approved"}
        assert agent.keys() == ["work:implement", "work:review", "work:release_approval", "decide:release_approval", "work:handoff"]  # decide:spec 도 재생됐다

    def test_preset_gate_answers_are_logged_as_preset(self, tmp_path):
        executor = AgentExecutor.from_factory(
            FACTORY, config=AgentConfig(workdir=tmp_path / "ws"), request="r", log_dir=tmp_path / "log",
            progress=lambda m: None, agent=FakeAgent(TestGates.SPEC_FLOW), gate_answers={"schema_signoff": ["approved"]},
        )
        run(executor)
        gate = json.loads((tmp_path / "log" / "03-spec-gate.json").read_text(encoding="utf-8"))
        assert gate["source"] == "preset"

    def test_diverging_path_stops_with_resume_mismatch(self, tmp_path):
        run(make(tmp_path, FakeAgent(FULL)))
        (tmp_path / "log" / "01-triage-work.json").unlink()  # 기록이 현재 경로와 어긋난 상황(팩토리 변경 등)
        agent = FakeAgent(FULL)
        trace = run(make(tmp_path, agent, replay=load_replay(tmp_path / "log")))
        assert trace.status == "resume-mismatch" and "triage" in trace.message
        assert agent.calls == []

    def test_load_replay_skips_errors_and_reports_last_number(self, tmp_path):
        run(make(tmp_path, FakeAgent({**TestGates.SPEC_FLOW, "work:implement": AgentError("agent-error", "x")}),
                 ask=lambda p: "approved"))
        replay = load_replay(tmp_path / "log")
        assert [(e["kind"], e["stage"]) for e in replay.events] == [
            ("work", "triage"), ("work", "spec"), ("gate", "spec"), ("decide", "spec")]
        assert replay.last_seq == 5  # 오류 기록(05)도 번호는 차지한다

    def test_empty_or_missing_log_dir_has_nothing_to_replay(self, tmp_path):
        assert load_replay(tmp_path / "nope").events == [] and load_replay(tmp_path / "nope").last_seq == 0


class TestFingerprint:
    def test_changes_when_the_definition_changes(self, tmp_path):
        copy = tmp_path / "factory"
        shutil.copytree(FACTORY, copy)
        before = _factory_fingerprint(copy)
        assert before == _factory_fingerprint(FACTORY)
        (copy / "stages" / "triage.md").write_text("다른 지시", encoding="utf-8")
        assert _factory_fingerprint(copy) != before


FLOW = {
    "work:triage": {"structured": {"summary": "스키마 변경", "next": "spec"}},
    "work:spec": {"structured": {"summary": "스펙", "openGates": ["schema_signoff"]}},
    "decide:spec": {"structured": {"next": "implement", "reason": "승인"}},
    "work:implement": {"structured": {"summary": "구현"}},
    "work:review": {"structured": {"summary": "통과", "next": "verify"}},
    "work:release_approval": {"structured": {"summary": "릴리즈 노트"}},
    "decide:release_approval": {"structured": {"next": "release", "reason": "승인"}},
    "work:handoff": {"structured": {"summary": "끝"}},
}


def resume_args(tmp_path, *extra, target="latest", root=FACTORY) -> list[str]:
    return ["run", str(root), "--resume", target, "--log-dir", str(tmp_path / "runs"), *extra]


def calls(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


class TestCliResume:
    def test_new_run_writes_meta_for_later_resume(self, tmp_path, stub):
        stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--model", "m1")) == 0
        (run_dir,) = (tmp_path / "runs").iterdir()
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        assert meta["request"] == "간단한 질문" and meta["model"] == "m1"
        assert Path(meta["workdir"]) == (tmp_path / "ws").resolve() and meta["factoryHash"] == _factory_fingerprint(FACTORY)

    def test_resume_continues_a_failed_run_in_the_same_workdir(self, tmp_path, stub, capsys):
        log = stub({**FLOW, "work:implement": {"exit": 3, "stderr": "boom"}})
        assert main(cli(tmp_path, "--yes", "--gate-answer", "schema_signoff=approved")) == 1
        capsys.readouterr()

        stub(FLOW)  # 원인을 고친 상황
        assert main(resume_args(tmp_path, "--yes", "--gate-answer", "release_signoff=approved", "--format", "json")) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["status"] == "completed" and [s["stage"] for s in out["steps"]][-1] == "handoff"
        assert out["run"]["replayedCalls"] == 3 and out["run"]["agentCalls"] == 8  # triage·spec·decide 3회 재사용 + 이번 implement·review·릴리즈 노트·판단·handoff 5회
        recorded = calls(log)
        assert len(recorded) == 4 + 5  # 첫 실행 4회(implement 실패 포함) + 이어하기 5회(implement 부터)
        ws = (tmp_path / "ws").resolve()
        assert {Path(c["cwd"]).resolve() for c in recorded} == {ws}  # --workdir 없이도 처음의 작업 폴더를 쓴다
        assert len(list((tmp_path / "runs").iterdir())) == 1  # 같은 기록 폴더를 이어서 쓴다

    def test_resume_by_explicit_path(self, tmp_path, stub):
        stub({**FLOW, "work:implement": {"exit": 3}})
        main(cli(tmp_path, "--yes", "--gate-answer", "schema_signoff=approved"))
        (run_dir,) = (tmp_path / "runs").iterdir()
        stub(FLOW)
        assert main(resume_args(tmp_path, "--yes", "--gate-answer", "release_signoff=approved", target=str(run_dir))) == 0

    def test_completed_run_is_not_resumed(self, tmp_path, stub):
        log = stub(SHORT)
        main(cli(tmp_path, "--yes"))
        n = len(calls(log))
        assert main(resume_args(tmp_path, "--yes", "--gate-answer", "release_signoff=approved")) == 2 and len(calls(log)) == n

    def test_request_cannot_be_combined_with_resume(self, tmp_path, stub):
        stub(SHORT)
        assert main(resume_args(tmp_path, "--yes", "--gate-answer", "release_signoff=approved", "--request", "다른 요청")) == 2

    def test_nothing_to_resume(self, tmp_path, stub):
        stub(SHORT)
        assert main(resume_args(tmp_path, "--yes", "--gate-answer", "release_signoff=approved")) == 2  # 기록 폴더가 없다
        (tmp_path / "runs" / "20260101-000000").mkdir(parents=True)
        assert main(resume_args(tmp_path, "--yes", "--gate-answer", "release_signoff=approved")) == 2  # meta.json 이 없다(이전 버전의 기록)

    def test_resume_requires_the_same_factory_root(self, tmp_path, stub):
        stub({**FLOW, "work:implement": {"exit": 3}})
        main(cli(tmp_path, "--yes", "--gate-answer", "schema_signoff=approved"))
        log = stub(FLOW)
        assert main(resume_args(tmp_path, "--yes", "--gate-answer", "release_signoff=approved", root=ROOT / "templates" / "memo-app")) == 2
        assert len(calls(log)) == 4  # 첫 실행의 호출뿐, 새 호출은 없다

    def test_warns_when_the_factory_changed_since_the_stop(self, tmp_path, stub, capsys):
        copy = tmp_path / "factory"
        shutil.copytree(FACTORY, copy)
        stub({**FLOW, "work:implement": {"exit": 3}})
        main(cli(tmp_path, "--yes", "--gate-answer", "schema_signoff=approved", root=copy))
        (copy / "stages" / "implement.md").write_text("구현 지시를 바꿨다", encoding="utf-8")
        stub(FLOW)
        capsys.readouterr()
        assert main(resume_args(tmp_path, "--yes", "--gate-answer", "release_signoff=approved", root=copy)) == 0
        assert "팩토리 정의가 중단 이후 바뀌었습니다" in capsys.readouterr().err

    def test_ctrl_c_exits_130_and_tells_how_to_resume(self, tmp_path, stub, monkeypatch, capsys):
        stub(SHORT)

        def interrupted(*a, **k):
            raise KeyboardInterrupt

        monkeypatch.setattr("sglab.cli.simulate", interrupted)
        assert main(cli(tmp_path, "--yes")) == 130
        err = capsys.readouterr().err
        assert "중단했습니다" in err and "--resume" in err and str(tmp_path / "runs") in err


class UsageAgent(FakeAgent):
    """FakeAgent 의 응답에 사용량·활동 기록을 붙인다."""

    def __call__(self, cfg, prompt, **kw):
        r = super().__call__(cfg, prompt, **kw)
        r.usage = {"inputTokens": 100, "outputTokens": 10}
        r.models = [{"model": "m1", "costUsd": r.cost_usd, "costBasis": "list"}]
        r.cost_basis, r.stop_reason = "list", "end_turn"
        r.trace = [{"kind": "tool", "id": "t", "name": "Read", "input": "{}"}]
        return r


class TestUsageRecording:
    def test_call_log_has_usage_models_basis_and_trace(self, tmp_path):
        run(make(tmp_path, UsageAgent(TestGates.SPEC_FLOW), ask=eof))
        log = json.loads((tmp_path / "log" / "01-triage-work.json").read_text(encoding="utf-8"))
        assert log["usage"] == {"inputTokens": 100, "outputTokens": 10} and log["models"][0]["model"] == "m1"
        assert log["costBasis"] == "list" and log["stopReason"] == "end_turn" and log["trace"][0]["name"] == "Read"

    def test_replay_restores_details_and_summary_totals_include_them(self, tmp_path):
        run(make(tmp_path, UsageAgent(TestGates.SPEC_FLOW), ask=eof))  # triage·spec 2회 호출
        executor = make(tmp_path, UsageAgent(TestGates.SPEC_FLOW), ask=lambda p: "approved", replay=load_replay(tmp_path / "log"))
        run(executor)
        s = executor.summary()
        assert s["usage"]["inputTokens"] == 100 * s["agentCalls"] and s["costBasis"] == "list"  # 재사용한 호출의 토큰도 합계에 들어간다
        replayed = load_replay(tmp_path / "log").events[0]["result"]
        assert replayed.usage["inputTokens"] == 100 and replayed.trace and replayed.cost_basis == "list"


class TestBackendRecording:
    def test_call_log_names_backend_profile_and_list_estimate_and_replay_restores_it(self, tmp_path):
        class Free(UsageAgent):
            def __call__(self, cfg, prompt, **kw):
                r = super().__call__(cfg, prompt, **kw)
                r.cost_usd, r.list_cost_usd, r.cost_basis = 0.0, 0.1, "free"
                return r

        ex = make(tmp_path, Free(TestGates.SPEC_FLOW), ask=eof)
        ex.config.profile = "freellm"
        run(ex)
        log = json.loads((tmp_path / "log" / "01-triage-work.json").read_text(encoding="utf-8"))
        assert log["backend"] == "claude" and log["profile"] == "freellm" and log["listCostUsd"] == 0.1 and log["costUsd"] == 0.0
        assert ex.total_cost == 0.0  # 가상 금액은 비용 상한에 세지 않는다
        assert load_replay(tmp_path / "log").events[0]["result"].list_cost_usd == 0.1
