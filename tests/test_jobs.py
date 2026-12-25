"""웹 UI 의 실행 관리(JobManager). docs/decisions.md D40. 대부분 가짜 launcher 로, 마지막 클래스만 실제 하위 프로세스(+가짜 claude)로 돈다."""

from __future__ import annotations

import json
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

from sglab.jobs import ControlConfig, JobBusy, JobError, JobManager

ROOT = Path(__file__).resolve().parent.parent
FACTORY = ROOT / "factory"
FAKE = ROOT / "tests" / "fixtures" / "fake_claude.py"


class FakeProc:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code


class Launcher:
    def __init__(self):
        self.calls: list[tuple[list[str], Path]] = []
        self.procs: list[FakeProc] = []

    def __call__(self, cmd, run_dir):
        self.calls.append((cmd, run_dir))
        self.procs.append(FakeProc())
        return self.procs[-1]


def cfg(tmp_path, **kw) -> ControlConfig:
    return ControlConfig(factory=FACTORY, workdir=tmp_path / "ws", log_dir=tmp_path / "runs", **kw)


def write_run(tmp_path, run_id, status="gate-pending", pending=True):
    d = tmp_path / "runs" / run_id
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({"root": str(FACTORY), "request": "r"}), encoding="utf-8")
    data = {"status": status, "steps": [], "run": {"totalCostUsd": 0, "agentCalls": 0}}
    if pending:
        data["pendingGate"] = {"gate": "schema_signoff", "stage": "spec", "prompt": "p", "outputs": "o"}
    (d / "run.json").write_text(json.dumps(data), encoding="utf-8")
    return d


class TestStart:
    def test_start_builds_a_safe_argument_list_and_returns_the_run_id(self, tmp_path):
        launcher = Launcher()
        jobs = JobManager(cfg(tmp_path, model="claude-haiku-5-5", stage_timeout=300, max_steps=20), launcher)
        run_id = jobs.start("  메모 앱을 만들어줘; rm -rf /  ")
        cmd, run_dir = launcher.calls[0]
        assert re.fullmatch(r"\d{8}-\d{6}", run_id) and run_dir == tmp_path / "runs" / run_id and run_dir.is_dir()
        assert cmd[1:4] == ["-m", "sglab", "run"] and str(FACTORY) in cmd
        assert cmd[cmd.index("--request") + 1] == "메모 앱을 만들어줘; rm -rf /"  # 인자 한 개로 넘긴다(셸을 거치지 않는다)
        for flag, value in [("--run-id", run_id), ("--workdir", str((tmp_path / "ws"))), ("--log-dir", str(tmp_path / "runs")),
                            ("--model", "claude-haiku-5-5"), ("--stage-timeout", "300"), ("--max-steps", "20")]:
            assert cmd[cmd.index(flag) + 1] == value
        assert "--yes" in cmd and "--permission-mode" not in cmd  # 권한 모드는 기본값(D29)을 바꾸지 못한다

    @pytest.mark.parametrize("bad", ["", "   ", "x" * 4001])
    def test_bad_request_is_rejected(self, tmp_path, bad):
        with pytest.raises(JobError):
            JobManager(cfg(tmp_path), Launcher()).start(bad)

    def test_only_one_job_at_a_time(self, tmp_path):
        launcher = Launcher()
        jobs = JobManager(cfg(tmp_path), launcher)
        first = jobs.start("첫 요청")
        assert jobs.running_ids() == {first}
        with pytest.raises(JobBusy):
            jobs.start("둘째 요청")
        launcher.procs[0].code = 0  # 끝났다
        assert jobs.running_ids() == set()
        assert jobs.start("둘째 요청") != first

    def test_run_ids_do_not_collide_within_a_second(self, tmp_path):
        launcher = Launcher()
        jobs = JobManager(cfg(tmp_path), launcher)
        ids = []
        for _ in range(3):
            ids.append(jobs.start("요청"))
            launcher.procs[-1].code = 0
        assert len(set(ids)) == 3


class TestGateAnswer:
    def test_resumes_with_the_gate_answer(self, tmp_path):
        write_run(tmp_path, "r1")
        launcher = Launcher()
        JobManager(cfg(tmp_path), launcher).answer_gate("r1", "approved")
        cmd, _ = launcher.calls[0]
        assert cmd[cmd.index("--resume") + 1] == str(tmp_path / "runs" / "r1")
        assert cmd[cmd.index("--gate-answer") + 1] == "schema_signoff=approved" and "--yes" in cmd and "--request" not in cmd

    def test_answer_may_contain_equals_and_unicode(self, tmp_path):
        write_run(tmp_path, "r1")
        launcher = Launcher()
        JobManager(cfg(tmp_path), launcher).answer_gate("r1", "revise: 제목은 100자=최대")
        assert launcher.calls[0][0][launcher.calls[0][0].index("--gate-answer") + 1] == "schema_signoff=revise: 제목은 100자=최대"

    @pytest.mark.parametrize("answer", ["", "   ", "x" * 2001])
    def test_bad_answer_is_rejected(self, tmp_path, answer):
        write_run(tmp_path, "r1")
        with pytest.raises(JobError):
            JobManager(cfg(tmp_path), Launcher()).answer_gate("r1", answer)

    def test_run_not_waiting_for_a_gate_is_rejected(self, tmp_path):
        write_run(tmp_path, "r1", status="completed", pending=False)
        with pytest.raises(JobError, match="게이트"):
            JobManager(cfg(tmp_path), Launcher()).answer_gate("r1", "approved")

    @pytest.mark.parametrize("run_id", ["nope", "../x", ".."])
    def test_unknown_or_unsafe_run_is_rejected(self, tmp_path, run_id):
        with pytest.raises(JobError):
            JobManager(cfg(tmp_path), Launcher()).answer_gate(run_id, "approved")

    def test_busy_when_another_job_runs(self, tmp_path):
        write_run(tmp_path, "r1")
        launcher = Launcher()
        jobs = JobManager(cfg(tmp_path), launcher)
        jobs.start("요청")
        with pytest.raises(JobBusy):
            jobs.answer_gate("r1", "approved")


class TestResume:
    def test_resumes_a_stopped_run(self, tmp_path):
        write_run(tmp_path, "r1", status="agent-timeout", pending=False)
        launcher = Launcher()
        JobManager(cfg(tmp_path), launcher).resume("r1")
        cmd, _ = launcher.calls[0]
        assert cmd[cmd.index("--resume") + 1] == str(tmp_path / "runs" / "r1") and "--gate-answer" not in cmd

    def test_completed_run_cannot_be_resumed(self, tmp_path):
        write_run(tmp_path, "r1", status="completed", pending=False)
        with pytest.raises(JobError):
            JobManager(cfg(tmp_path), Launcher()).resume("r1")

    def test_run_that_is_running_cannot_be_resumed(self, tmp_path):
        launcher = Launcher()
        jobs = JobManager(cfg(tmp_path), launcher)
        rid = jobs.start("요청")
        (tmp_path / "runs" / rid / "meta.json").write_text("{}", encoding="utf-8")
        with pytest.raises((JobBusy, JobError)):
            jobs.resume(rid)


def mini_factory(tmp_path) -> Path:
    """운영 팩토리 복사본에서 spec 승인 뒤 바로 handoff 로 가게 줄인다(verify 가 실제 uv 를 부르지 않게)."""
    dst = tmp_path / "factory"
    shutil.copytree(FACTORY, dst)
    y = dst / "factory.yaml"
    text = y.read_text(encoding="utf-8")
    old = "        - stage: implement\n          when: 스펙이 승인되어 구현할 수 있는 경우.\n"
    assert old in text
    y.write_text(text.replace(old, "        - stage: handoff\n          when: 스펙이 승인되어 구현할 수 있는 경우.\n"), encoding="utf-8")
    return dst


class TestRealSubprocess:
    """실제 `python -m sglab run` 하위 프로세스를 가짜 claude 로 돌려 시작 → 게이트 멈춤 → 응답으로 이어하기를 확인한다."""

    def wait(self, jobs, timeout=60):
        end = time.time() + timeout
        while jobs.running_ids() and time.time() < end:
            time.sleep(0.2)
        assert not jobs.running_ids(), "하위 프로세스가 끝나지 않았다"

    def test_start_stops_at_gate_then_answer_completes(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SGLAB_AGENT_COMMAND", json.dumps([sys.executable, str(FAKE)]))
        script = {
            "work:triage": {"structured": {"summary": "스키마 변경", "next": "spec"}},
            "work:spec": {"structured": {"summary": "스펙", "openGates": ["schema_signoff"]}},
            "decide:spec": {"structured": {"next": "handoff", "reason": "승인"}},
            "work:handoff": {"structured": {"summary": "끝"}},
        }
        (tmp_path / "script.json").write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
        monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(tmp_path / "script.json"))
        config = ControlConfig(factory=mini_factory(tmp_path), workdir=tmp_path / "ws", log_dir=tmp_path / "runs", max_steps=20)
        jobs = JobManager(config)
        run_id = jobs.start("스키마를 바꾸는 요청")
        self.wait(jobs)
        run = json.loads((tmp_path / "runs" / run_id / "run.json").read_text(encoding="utf-8"))
        assert run["status"] == "gate-pending" and run["pendingGate"]["gate"] == "schema_signoff"
        assert "게이트" in (tmp_path / "runs" / run_id / "progress.log").read_text(encoding="utf-8")

        jobs.answer_gate(run_id, "approved")
        self.wait(jobs)
        run = json.loads((tmp_path / "runs" / run_id / "run.json").read_text(encoding="utf-8"))
        assert run["status"] == "completed" and [s["stage"] for s in run["steps"]] == ["triage", "spec", "handoff"]
        assert run["steps"][1]["gates"] == {"schema_signoff": "approved"}
        assert "pendingGate" not in run
