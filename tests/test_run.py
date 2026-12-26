"""에이전트 실행(`sglab run`, AgentExecutor) 테스트. 가짜 에이전트만 쓰므로 비용이 들지 않는다. docs/decisions.md D26~D30."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from sglab.agent import READ_TOOLS, AgentConfig, AgentError, AgentResult
from sglab.cli import main
from sglab.executor import AgentExecutor
from sglab.runtime import Scenario, simulate

ROOT = Path(__file__).resolve().parent.parent
FACTORY = ROOT / "factory"
FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_claude.py"


class FakeAgent:
    """call_agent 대역. 프롬프트에서 호출 종류·stage 를 읽어 미리 정한 응답을 돌려준다."""

    def __init__(self, script: dict):
        self.script = script
        self.calls: list[dict] = []

    def __call__(self, cfg, prompt, *, tools, schema, system_prompt="", permission_mode=None) -> AgentResult:
        if "# 판단할 것" in prompt:
            key = "decide:" + re.search(r"'([^']+)' 다음에", prompt).group(1)
        else:
            key = "work:" + re.search(r"# 현재 단계: (\S+)", prompt).group(1)
        self.calls.append({"key": key, "prompt": prompt, "tools": tools, "schema": schema, "mode": permission_mode, "system": system_prompt})
        resp = self.script[key]
        if isinstance(resp, list):
            resp = resp.pop(0)
        if isinstance(resp, Exception):
            raise resp
        return AgentResult(text="", structured=resp, cost_usd=0.1, duration_ms=10, turns=1, denials=[], session_id="s")

    def keys(self) -> list[str]:
        return [c["key"] for c in self.calls]


class FakeTools:
    """verify·release 대역(실제 uv·git 을 부르지 않는다). 호출을 기록한다."""

    def __init__(self, passed=True):
        self.passed, self.verifies, self.releases = passed, [], []

    def verify(self, wd, **kw):
        from sglab.verify import Check, VerifyResult
        self.verifies.append(wd)
        return VerifyResult(self.passed, [Check("pytest", self.passed, "3 passed" if self.passed else "1 failed")])

    def release(self, wd, run_id, request, notes, archive_dir, bump="minor"):
        self.releases.append({"run_id": run_id, "notes": notes, "archive_dir": archive_dir, "bump": bump})
        n = len(self.releases)
        return {"version": f"v0.{n}", "tag": f"v0.{n}", "commit": "abcdef1234567890", "archive": str(archive_dir / f"ws-v0.{n}.zip"), "changelog": "CHANGELOG.md"}


def make(tmp_path, agent, ask=None, gate_answers=None, progress=None, tools=None, **kw) -> AgentExecutor:
    tools = tools or FakeTools()
    gate_answers = {"release_signoff": ["approved"], **(gate_answers or {})}  # 릴리즈 승인 게이트는 늘 열린다
    return AgentExecutor.from_factory(
        FACTORY, config=AgentConfig(workdir=tmp_path / "ws"), request="메모에 태그를 추가해줘",
        log_dir=tmp_path / "log", ask=ask, progress=progress or (lambda msg: None), agent=agent, gate_answers=gate_answers,
        verify_fn=tools.verify, release_fn=tools.release, **kw,
    )


def run(executor) -> object:
    return simulate(FACTORY, Scenario(max_steps=20), executor)


FULL = {
    "work:triage": {"summary": "범위 작음", "next": "implement"},
    "work:implement": {"summary": "구현 완료, pytest 통과"},
    "work:review": {"summary": "문제 없음", "next": "verify"},
    "work:release_approval": {"summary": "릴리즈 노트 초안", "openGates": []},
    "decide:release_approval": {"next": "release", "reason": "승인됨"},
    "work:handoff": {"summary": "전달 완료"},
}


class TestFlow:
    def test_completes_the_whole_blueprint(self, tmp_path):
        agent = FakeAgent(FULL)
        executor = make(tmp_path, agent)
        trace = run(executor)
        assert trace.status == "completed"
        assert agent.keys() == ["work:triage", "work:implement", "work:review", "work:release_approval", "decide:release_approval", "work:handoff"]
        assert [s.stage for s in trace.steps] == ["triage", "implement", "review", "verify", "release_approval", "release", "handoff"]
        assert executor.summary() == {"totalCostUsd": 0.6, "agentCalls": 6}  # verify·release 는 에이전트를 부르지 않는다
        assert trace.meta == {"totalCostUsd": 0.6, "agentCalls": 6}

    def test_summaries_are_passed_to_the_next_stage(self, tmp_path):
        agent = FakeAgent(FULL)
        run(make(tmp_path, agent))
        review_prompt = agent.calls[2]["prompt"]
        assert "구현 완료, pytest 통과" in review_prompt and "메모에 태그를 추가해줘" in review_prompt

    def test_tools_follow_the_worker_role(self, tmp_path):
        agent = FakeAgent(FULL)
        run(make(tmp_path, agent))
        tools = {c["key"]: c["tools"] for c in agent.calls}
        assert tools["work:triage"] == READ_TOOLS
        assert "Bash" in tools["work:review"] and "Edit" not in tools["work:review"] and "Write" not in tools["work:review"]
        assert "Bash" in tools["work:implement"] and "Edit" in tools["work:implement"]
        assert "Bash" not in tools["work:handoff"]

    def test_next_is_asked_only_when_there_are_several_candidates(self, tmp_path):
        agent = FakeAgent(FULL)
        run(make(tmp_path, agent))
        by_key = {c["key"]: c["schema"] for c in agent.calls}
        assert by_key["work:triage"]["properties"]["next"]["enum"] == ["spec", "implement", "handoff"]
        assert "next" not in by_key["work:implement"]["properties"]  # to: review (하나)

    def test_bash_rules_are_told_only_to_roles_that_have_bash(self, tmp_path):
        # 허용 목록을 모르면 에이전트가 복합 명령·python -m pytest 를 시도하다 거부당하고 테스트를 포기한다.
        agent = FakeAgent(FULL)
        run(make(tmp_path, agent))
        system = {c["key"]: c["system"] for c in agent.calls}
        assert "uv run pytest" in system["work:implement"] and "&&" in system["work:implement"]
        assert "uv run pytest" not in system["work:triage"]
        # 리뷰어는 테스트 실행만 허용되고(uv sync 없음), 고치지 않는다는 규칙을 듣는다.
        assert "uv run pytest" in system["work:review"] and "uv sync" not in system["work:review"]
        assert "고치지 않는다" in system["work:review"] and "고치지 않는다" not in system["work:implement"]
        assert "uv sync" in system["work:implement"]

    def test_logs_are_written_per_call(self, tmp_path):
        run(make(tmp_path, FakeAgent(FULL)))
        names = sorted(p.name for p in (tmp_path / "log").iterdir())
        assert names == ["01-triage-work.json", "02-implement-work.json", "03-review-work.json", "04-verify-work.json",
                         "05-release_approval-work.json", "06-release_approval-gate.json", "07-release_approval-decide.json",
                         "08-release-work.json", "09-handoff-work.json"]
        data = json.loads((tmp_path / "log" / names[0]).read_text(encoding="utf-8"))
        assert data["stage"] == "triage" and data["costUsd"] == 0.1 and "메모에 태그" in data["prompt"]

    def test_picking_outside_the_candidates_stops(self, tmp_path):
        script = {**FULL, "work:triage": {"summary": "x", "next": "nowhere"}}
        trace = run(make(tmp_path, FakeAgent(script)))
        assert trace.status == "invalid-choice"


class TestGates:
    SPEC_FLOW = {
        "work:triage": {"summary": "스키마 변경", "next": "spec"},
        "work:spec": {"summary": "스펙 작성", "openGates": ["schema_signoff"]},
        "decide:spec": {"next": "implement", "reason": "승인됨"},
        "work:implement": {"summary": "구현"},
        "work:review": {"summary": "통과", "next": "verify"},
        "work:release_approval": {"summary": "릴리즈 노트", "openGates": []},
        "decide:release_approval": {"next": "release", "reason": "승인"},
        "work:handoff": {"summary": "끝"},
    }

    def test_human_answer_feeds_the_decision(self, tmp_path):
        agent = FakeAgent(self.SPEC_FLOW)
        asked: list[str] = []
        trace = run(make(tmp_path, agent, ask=lambda p: asked.append(p) or "approved"))
        assert trace.status == "completed" and asked == ["응답> "]
        assert trace.steps[1].gates == {"schema_signoff": "approved"}
        decide = next(c for c in agent.calls if c["key"] == "decide:spec")
        assert "approved" in decide["prompt"]  # 사람의 응답이 분기 판단의 근거로 전달된다
        assert decide["mode"] == "plan" and decide["tools"] == READ_TOOLS
        # 게이트가 있는 stage 는 작업 호출에서 next 를 묻지 않는다
        assert "next" not in agent.calls[1]["schema"]["properties"]

    def test_no_answer_stops_with_gate_pending(self, tmp_path):
        def eof(prompt):
            raise EOFError

        agent = FakeAgent(self.SPEC_FLOW)
        trace = run(make(tmp_path, agent, ask=eof))
        assert trace.status == "gate-pending"
        assert "decide:spec" not in agent.keys()

    def test_blank_answers_are_retried_then_stop(self, tmp_path):
        answers = iter(["", "  ", ""])
        trace = run(make(tmp_path, FakeAgent(self.SPEC_FLOW), ask=lambda p: next(answers)))
        assert trace.status == "gate-pending"

    def test_gate_stays_closed_when_the_agent_does_not_open_it(self, tmp_path):
        script = {**self.SPEC_FLOW, "work:spec": {"summary": "스키마 변경 없음", "openGates": []}}
        agent = FakeAgent(script)
        trace = run(make(tmp_path, agent, ask=lambda p: pytest.fail("묻지 않아야 한다")))
        assert trace.status == "completed" and trace.steps[1].gates == {}
        # 게이트를 정의한 stage 는 열리지 않아도 작업 호출에서 next 를 묻지 않고, 별도의 decide 로 고른다.
        assert "decide:spec" in agent.keys()


class TestDecisionsOpenTheGate:
    """N7: 에이전트가 요청의 충돌·모호함을 혼자 해석했다고 보고하면(`decisions`) 조건 게이트가 열리고 사람에게 그 해석이 보인다."""

    DECIDED = {**TestGates.SPEC_FLOW, "work:spec": {
        "summary": "스펙", "openGates": [], "decisions": ["'항상 JSON' 과 '텍스트 유지' 가 충돌해 --format 옵션으로 풀었다"]}}

    def test_schema_offers_decisions_only_for_stages_with_conditional_gates(self, tmp_path):
        agent = FakeAgent(self.DECIDED)
        run(make(tmp_path, agent, ask=lambda p: "approved"))
        spec = next(c for c in agent.calls if c["key"] == "work:spec")
        assert spec["schema"]["properties"]["decisions"]["type"] == "array"
        assert "decisions" in spec["prompt"] or "해석" in spec["prompt"]
        implement = next(c for c in agent.calls if c["key"] == "work:implement")
        assert "decisions" not in implement["schema"]["properties"]

    def test_decisions_open_the_gate_even_if_the_agent_did_not_and_are_shown(self, tmp_path):
        said: list[str] = []
        asked: list[str] = []
        trace = run(make(tmp_path, FakeAgent(self.DECIDED), ask=lambda p: asked.append(p) or "approved", progress=said.append))
        assert trace.status == "completed" and asked == ["응답> "]
        assert trace.steps[1].gates == {"schema_signoff": "approved"}
        shown = "\n".join(said)
        assert "사람이 확인할 해석" in shown and "--format 옵션으로 풀었다" in shown
        assert trace.steps[1].run["decisions"] == ["'항상 JSON' 과 '텍스트 유지' 가 충돌해 --format 옵션으로 풀었다"]

    def test_pending_gate_carries_the_decisions(self, tmp_path):
        executor = make(tmp_path, FakeAgent(self.DECIDED), ask=lambda p: (_ for _ in ()).throw(EOFError()))
        trace = run(executor)
        assert trace.status == "gate-pending"
        assert executor.pending_gate["decisions"] == ["'항상 JSON' 과 '텍스트 유지' 가 충돌해 --format 옵션으로 풀었다"]

    def test_preset_approval_warns_that_decisions_were_not_reviewed(self, tmp_path):
        said: list[str] = []
        run(make(tmp_path, FakeAgent(self.DECIDED), ask=lambda p: pytest.fail("묻지 않아야 한다"),
                 gate_answers={"schema_signoff": ["approved"]}, progress=said.append))
        assert any("미리 지정한 응답" in m for m in said) and any("해석" in m and "검토 없이" in m for m in said)

    def test_no_decisions_keeps_the_old_behaviour(self, tmp_path):
        script = {**TestGates.SPEC_FLOW, "work:spec": {"summary": "변경 없음", "openGates": [], "decisions": []}}
        trace = run(make(tmp_path, FakeAgent(script), ask=lambda p: pytest.fail("묻지 않아야 한다")))
        assert trace.steps[1].gates == {}


class TestStuckProtection:
    """P1(F1 실측): 풀 수 없는 요청에서 review↔implement 가 비용 상한까지 도는 것을 막고, 막힘을 사람에게 올린다(D58)."""

    REJECT = {"summary": "수정 요청: 코드가 바뀌지 않았다", "next": "implement"}

    def test_review_rejections_stop_at_the_limit(self, tmp_path):
        agent = FakeAgent({**FULL, "work:review": self.REJECT})
        executor = make(tmp_path, agent, max_review_rounds=3)
        trace = run(executor)
        assert trace.status == "review-limit" and "3번" in trace.message
        assert agent.keys().count("work:implement") == 3 and agent.keys().count("work:review") == 3

    def test_default_limit_is_four_and_approval_never_counts(self, tmp_path):
        assert make(tmp_path, FakeAgent(FULL)).max_review_rounds == 4
        two_rejections = [self.REJECT, self.REJECT, {"summary": "통과", "next": "verify"}]
        trace = run(make(tmp_path, FakeAgent({**FULL, "work:review": two_rejections})))
        assert trace.status == "completed"

    def test_forward_review_after_a_verify_failure_is_not_a_rejection(self, tmp_path):
        class FlakyVerify(FakeTools):  # 첫 verify 만 실패한다
            def verify(self, wd, **kw):
                self.passed = bool(self.verifies)
                return super().verify(wd)
        agent = FakeAgent({**FULL, "work:review": [{"summary": "통과", "next": "verify"}, {"summary": "통과", "next": "verify"}]})
        trace = run(make(tmp_path, agent, tools=FlakyVerify(), max_review_rounds=1))
        assert trace.status == "completed"  # review → verify 는 앞으로 가는 것이다(verify 가 이미 방문됐어도 수정 요청이 아니다)

    def test_limit_must_be_positive(self, tmp_path):
        with pytest.raises(ValueError):
            make(tmp_path, FakeAgent(FULL), max_review_rounds=0)

    def test_blocked_report_asks_the_human_and_retries_with_the_instruction(self, tmp_path):
        agent = FakeAgent({**FULL, "work:implement": [{"summary": "구현하지 못했다", "blocked": "패키지 foo 를 설치할 수 없다"}, {"summary": "대체 구현 완료"}]})
        asked: list[str] = []
        said: list[str] = []
        trace = run(make(tmp_path, agent, ask=lambda p: asked.append(p) or "foo 대신 표준 라이브러리로 해줘", progress=said.append))
        assert trace.status == "completed" and agent.keys().count("work:implement") == 2 and asked == ["응답> "]
        retry = [c for c in agent.calls if c["key"] == "work:implement"][1]
        assert "foo 대신 표준 라이브러리로 해줘" in retry["prompt"] and "패키지 foo 를 설치할 수 없다" in retry["prompt"]
        assert any("패키지 foo 를 설치할 수 없다" in m for m in said)  # 사람이 막힌 이유를 본다
        impl = next(s for s in trace.steps if s.stage == "implement")
        assert impl.run["summary"] == "대체 구현 완료" and abs(impl.run["costUsd"] - 0.2) < 1e-9  # 두 호출의 비용을 합한다

    def test_blocked_without_a_human_stops_cheaply_as_gate_pending(self, tmp_path):
        agent = FakeAgent({**FULL, "work:implement": {"summary": "x", "blocked": "패키지 foo 를 설치할 수 없다"}})
        executor = make(tmp_path, agent, ask=eof_ask)
        trace = run(executor)
        assert trace.status == "gate-pending" and agent.keys() == ["work:triage", "work:implement"]  # review 로 돌지 않는다
        assert executor.pending_gate["gate"] == "blocked" and "패키지 foo" in executor.pending_gate["prompt"]

    def test_abort_answer_stops_as_blocked(self, tmp_path):
        agent = FakeAgent({**FULL, "work:implement": {"summary": "x", "blocked": "불가능"}})
        trace = run(make(tmp_path, agent, ask=lambda p: "abort"))
        assert trace.status == "blocked" and "불가능" in trace.message and agent.keys().count("work:implement") == 1

    def test_blocked_is_offered_only_to_roles_that_edit(self, tmp_path):
        agent = FakeAgent(FULL)
        run(make(tmp_path, agent))
        props = {c["key"]: c["schema"]["properties"] for c in agent.calls}
        assert props["work:implement"]["blocked"]["type"] == "string"
        assert "blocked" not in props["work:review"] and "blocked" not in props["work:triage"]

    def test_repeated_blocks_are_bounded(self, tmp_path):
        agent = FakeAgent({**FULL, "work:implement": {"summary": "x", "blocked": "계속 막힘"}})
        trace = run(make(tmp_path, agent, ask=lambda p: "다시 해봐"))
        assert trace.status == "blocked" and agent.keys().count("work:implement") == 4  # 처음 + 사람 지시 3번


def eof_ask(prompt):
    raise EOFError


class TestPresetGateAnswers:
    """--gate-answer: 미리 지정한 응답을 사람에게 묻기 전에 쓴다."""

    def test_preset_answer_skips_the_prompt(self, tmp_path):
        agent = FakeAgent(TestGates.SPEC_FLOW)
        said: list[str] = []
        executor = make(tmp_path, agent, ask=lambda p: pytest.fail("묻지 않아야 한다"),
                        gate_answers={"schema_signoff": ["approved"]}, progress=said.append)
        trace = run(executor)
        assert trace.status == "completed" and trace.steps[1].gates == {"schema_signoff": "approved"}
        assert any("미리 지정한 응답" in m for m in said)  # 사람이 답한 것이 아님을 진행 출력에 남긴다
        decide = next(c for c in agent.calls if c["key"] == "decide:spec")
        assert "approved" in decide["prompt"]
        assert executor.unused_gate_answers() == {}

    def test_answers_are_consumed_in_order_then_fall_back_to_the_human(self, tmp_path):
        # spec 을 두 번 방문한다: 첫 방문은 지정값(revise), 둘째 방문은 지정값이 소진되어 사람에게 묻는다.
        script = {**TestGates.SPEC_FLOW, "decide:spec": [
            {"next": "spec", "reason": "revise"}, {"next": "implement", "reason": "approved"}]}
        asked: list[str] = []
        executor = make(tmp_path, FakeAgent(script), ask=lambda p: asked.append(p) or "approved",
                        gate_answers={"schema_signoff": ["revise"]})
        trace = run(executor)
        spec_steps = [s for s in trace.steps if s.stage == "spec"]
        assert [s.gates["schema_signoff"] for s in spec_steps] == ["revise", "approved"]
        assert asked == ["응답> "]  # 사람에게는 한 번만 물었다

    def test_unused_answers_are_reported(self, tmp_path):
        executor = make(tmp_path, FakeAgent(FULL), gate_answers={"no_such_gate": ["x"], "schema_signoff": ["approved"]})
        run(executor)
        assert executor.unused_gate_answers() == {"no_such_gate": ["x"], "schema_signoff": ["approved"]}  # release_signoff 는 쓰였다


class TestFailures:
    @pytest.mark.parametrize("status", ["agent-error", "agent-timeout", "agent-not-found"])
    def test_agent_failures_become_trace_status(self, tmp_path, status):
        script = {**FULL, "work:implement": AgentError(status, "실패")}
        executor = make(tmp_path, FakeAgent(script))
        trace = run(executor)
        assert trace.status == status and "implement" in trace.message
        assert [s.stage for s in trace.steps][-1] == "implement" or trace.steps[-1].stage == "triage"
        log = json.loads((tmp_path / "log" / "02-implement-work.json").read_text(encoding="utf-8"))
        assert log["status"] == status and log["costUsd"] is None and log["costKnown"] is False  # 비용을 모르면 0 이 아니라 알 수 없음(D59)


# ---- CLI ----


@pytest.fixture
def stub(tmp_path, monkeypatch):
    """SGLAB_AGENT_COMMAND 를 가짜 claude 로 돌리고, 응답을 심는 함수를 돌려준다."""
    monkeypatch.setenv("SGLAB_AGENT_COMMAND", json.dumps([sys.executable, str(FAKE)]))
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    tools = FakeTools()  # CLI 시험에서도 실제 uv·git 릴리즈는 하지 않는다
    monkeypatch.setattr("sglab.executor.run_verify", tools.verify)
    monkeypatch.setattr("sglab.executor.make_release", tools.release)

    def install(script: dict) -> Path:
        path = tmp_path / "script.json"
        path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
        monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(path))
        return log

    return install


def cli(tmp_path, *extra, root=FACTORY) -> list[str]:
    return ["run", str(root), "--request", "간단한 질문", "--workdir", str(tmp_path / "ws"), "--log-dir", str(tmp_path / "runs"), *extra]


SHORT = {
    "work:triage": {"structured": {"summary": "단순 질문", "next": "handoff"}},
    "work:handoff": {"structured": {"summary": "답변함"}},
}


class TestCli:
    def test_runs_to_completion_with_json_output(self, tmp_path, stub, capsys):
        log = stub(SHORT)
        code = main(cli(tmp_path, "--yes", "--format", "json"))
        out = json.loads(capsys.readouterr().out)
        assert code == 0 and out["status"] == "completed"
        assert [s["stage"] for s in out["steps"]] == ["triage", "handoff"]
        assert out["run"]["agentCalls"] == 2 and out["run"]["totalCostUsd"] == pytest.approx(0.02)
        assert (Path(out["logDir"]) / "run.json").exists()
        assert len(log.read_text(encoding="utf-8").splitlines()) == 2
        assert (tmp_path / "ws").is_dir()

    def test_warns_when_model_is_not_pinned(self, tmp_path, stub, capsys):
        stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--format", "json")) == 0
        assert "미지정 — CLI 기본 모델" in capsys.readouterr().err

    def test_no_model_warning_when_model_is_given(self, tmp_path, stub, capsys):
        stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--format", "json", "--model", "claude-sonnet-5-5")) == 0
        assert "미지정 — CLI 기본 모델" not in capsys.readouterr().err

    def test_completed_run_commits_deliverable_and_tags_it(self, tmp_path, stub, capsys):
        stub(SHORT)
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "app.py").write_text("print(1)\n", encoding="utf-8")  # 에이전트가 만든 파일을 흉내
        assert main(cli(tmp_path, "--yes", "--format", "json")) == 0
        out = json.loads(capsys.readouterr().out)
        d = out["deliverable"]
        assert d["tag"] == f"run/{Path(out['logDir']).name}" and d["commit"] and d["changedFiles"] >= 1 and d["base"] is None
        meta = json.loads((Path(out["logDir"]) / "meta.json").read_text(encoding="utf-8"))
        assert meta["baseCommit"] is None
        assert (ws / ".git").is_dir()

    def test_failed_run_is_not_committed(self, tmp_path, stub, capsys):
        stub({"work:triage": {"exit": 3, "stderr": "boom"}})
        assert main(cli(tmp_path, "--yes", "--format", "json")) == 1
        assert "deliverable" not in json.loads(capsys.readouterr().out)

    def test_run_continues_without_git(self, tmp_path, stub, capsys, monkeypatch):
        from sglab import deliverable
        monkeypatch.setattr(deliverable.shutil, "which", lambda name: None)
        stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--format", "json")) == 0
        captured = capsys.readouterr()
        assert "deliverable" not in json.loads(captured.out) and "git" in captured.err

    def test_text_output_reports_cost(self, tmp_path, stub, capsys):
        stub(SHORT)
        assert main(cli(tmp_path, "--yes")) == 0
        assert "에이전트 호출 2회" in capsys.readouterr().out

    def test_non_completed_run_exits_1(self, tmp_path, stub):
        stub({"work:triage": {"exit": 3, "stderr": "boom"}})
        assert main(cli(tmp_path, "--yes")) == 1

    def test_requires_yes_when_not_interactive(self, tmp_path, stub):
        log = stub(SHORT)
        assert main(cli(tmp_path)) == 2
        assert not log.exists()  # 확인 없이는 에이전트를 부르지 않는다

    def test_empty_request_is_rejected(self, tmp_path, stub):
        log = stub(SHORT)
        args = cli(tmp_path, "--yes")
        args[args.index("--request") + 1] = "   "
        assert main(args) == 2 and not log.exists()

    @pytest.mark.parametrize("workdir", [FACTORY, ROOT, FACTORY / "stages"])
    def test_workdir_overlapping_the_factory_is_rejected(self, tmp_path, stub, workdir):
        log = stub(SHORT)
        args = cli(tmp_path, "--yes")
        args[args.index("--workdir") + 1] = str(workdir)
        assert main(args) == 2 and not log.exists()

    def test_invalid_factory_never_reaches_the_agent(self, tmp_path, stub):
        log = stub(SHORT)
        empty = tmp_path / "empty"
        empty.mkdir()
        assert main(cli(tmp_path, "--yes", root=empty)) == 2 and not log.exists()

    @pytest.mark.parametrize("flag,value", [("--max-steps", "0"), ("--stage-timeout", "0")])
    def test_limits_must_be_positive(self, tmp_path, stub, flag, value):
        log = stub(SHORT)
        assert main(cli(tmp_path, "--yes", flag, value)) == 2 and not log.exists()

    def test_gate_answer_option_answers_without_a_terminal(self, tmp_path, stub, capsys):
        script = {
            "work:triage": {"structured": {"summary": "스키마 변경", "next": "spec"}},
            "work:spec": {"structured": {"summary": "스펙", "openGates": ["schema_signoff"]}},
            "decide:spec": {"structured": {"next": "implement", "reason": "승인"}},
            "work:implement": {"structured": {"summary": "구현"}},
            "work:review": {"structured": {"summary": "통과", "next": "verify"}},
            "work:release_approval": {"structured": {"summary": "릴리즈 노트"}},
            "decide:release_approval": {"structured": {"next": "release", "reason": "승인"}},
            "work:handoff": {"structured": {"summary": "끝"}},
        }
        log = stub(script)
        code = main(cli(tmp_path, "--yes", "--format", "json", "--gate-answer", "schema_signoff=approved=ok", "--gate-answer", "release_signoff=approved"))
        out = json.loads(capsys.readouterr().out)
        assert code == 0 and out["steps"][1]["gates"] == {"schema_signoff": "approved=ok"}  # 첫 '=' 에서만 나눈다
        assert out["gateAnswers"] == {"schema_signoff": ["approved=ok"], "release_signoff": ["approved"]}  # 사전 지정 사실을 결과에 남긴다
        assert len(log.read_text(encoding="utf-8").splitlines()) == 8  # triage, spec, decide, implement, review, 릴리즈 노트, 판단, handoff

    @pytest.mark.parametrize("bad", ["schema_signoff", "=approved", "schema_signoff=  "])
    def test_malformed_gate_answer_is_rejected(self, tmp_path, stub, bad):
        log = stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--gate-answer", bad)) == 2 and not log.exists()

    def test_max_steps_stops_the_run(self, tmp_path, stub):
        log = stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--max-steps", "1")) == 1
        assert len(log.read_text(encoding="utf-8").splitlines()) == 1


class TestRunIdAndPendingGate:
    """웹 UI 가 실행을 시작·이어하기 위해 필요한 CLI 기능(D40)."""

    def test_run_id_names_the_log_folder(self, tmp_path, stub):
        stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--run-id", "web-001")) == 0
        assert (tmp_path / "runs" / "web-001" / "meta.json").is_file()

    @pytest.mark.parametrize("bad", ["../x", "a b", "", ".hidden", "a/b"])
    def test_invalid_run_id_is_rejected(self, tmp_path, stub, bad):
        log = stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--run-id", bad)) == 2 and not log.exists()

    def test_existing_run_with_meta_is_rejected_but_empty_folder_is_fine(self, tmp_path, stub):
        stub(SHORT)
        (tmp_path / "runs" / "pre").mkdir(parents=True)  # 서버가 진행 로그를 담으려고 미리 만든 폴더
        assert main(cli(tmp_path, "--yes", "--run-id", "pre")) == 0
        stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--run-id", "pre")) == 2  # 이미 기록이 있다

    def test_gate_pending_result_names_the_gate_and_its_prompt(self, tmp_path, stub, monkeypatch, capsys):
        script = {"work:triage": {"structured": {"summary": "스키마 변경", "next": "spec"}},
                  "work:spec": {"structured": {"summary": "스펙", "openGates": ["schema_signoff"]}}}
        stub(script)

        def eof(prompt=""):
            raise EOFError

        monkeypatch.setattr("builtins.input", eof)
        assert main(cli(tmp_path, "--yes", "--format", "json", "--run-id", "g1")) == 1
        out = json.loads(capsys.readouterr().out)
        assert out["status"] == "gate-pending"
        pg = out["pendingGate"]
        assert pg["gate"] == "schema_signoff" and pg["stage"] == "spec" and "스펙을 검토" in pg["prompt"] and "approved" in pg["outputs"]
        saved = json.loads((tmp_path / "runs" / "g1" / "run.json").read_text(encoding="utf-8"))
        assert saved["pendingGate"] == pg

    def test_completed_run_has_no_pending_gate(self, tmp_path, stub, capsys):
        stub(SHORT)
        main(cli(tmp_path, "--yes", "--format", "json"))
        assert "pendingGate" not in json.loads(capsys.readouterr().out)
