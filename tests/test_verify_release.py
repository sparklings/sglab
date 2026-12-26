"""verify·release 단계 테스트. docs/decisions.md D37. uv 는 부르지 않고(runner 대체) git 은 실제로 쓴다."""

from __future__ import annotations

import zipfile
from pathlib import Path

from sglab.deliverable import ensure_repo, tags
from sglab.release import make_release, next_version
from sglab.verify import run_verify


def runner_with(results: dict):
    calls = []

    def run(cmd, cwd, timeout):
        text = " ".join(cmd)
        key = "probe" if "probe_deliverable.py" in text else "help" if "--help" in text else "regress" if ".regress_prev" in text else "pytest"
        calls.append(key)
        return results[key]

    run.calls = calls
    return run


class TestVerify:
    def test_passes_when_pytest_passes_and_no_app(self, tmp_path):
        r = runner_with({"pytest": (0, "21 passed in 1.0s")})
        res = run_verify(tmp_path, r)
        assert res.passed and [c.name for c in res.checks] == ["pytest"] and "21 passed" in res.checks[0].detail
        assert r.calls == ["pytest"]

    def test_fails_when_pytest_fails(self, tmp_path):
        res = run_verify(tmp_path, runner_with({"pytest": (1, "1 failed, 3 passed in 1s")}))
        assert not res.passed and "failed" in res.checks[0].detail
        assert res.summary.startswith("verify 실패")

    def test_runs_probe_for_flask_app_and_lists_failures(self, tmp_path):
        (tmp_path / "app.py").write_text("def create_app(db): ...\n", encoding="utf-8")
        probe_out = '{"큰 id GET edit": 500, "실패": ["큰 id GET edit"]}'
        res = run_verify(tmp_path, runner_with({"pytest": (0, "3 passed"), "probe": (1, probe_out)}))
        assert not res.passed and res.checks[1].name == "점검 도구" and res.checks[1].detail == "큰 id GET edit"

    def test_probe_pass_counts_tests(self, tmp_path):
        (tmp_path / "app.py").write_text("def create_app(db): ...\n", encoding="utf-8")
        res = run_verify(tmp_path, runner_with({"pytest": (0, "3 passed"), "probe": (0, '{"a": 1, "b": 2, "실패": []}')}))
        assert res.passed and res.checks[1].detail == "2개 시험"

    def test_command_line_script_gets_a_help_smoke_check(self, tmp_path):
        # Flask 앱이 아닌 결과물(CLI·데이터 스크립트)은 pytest 만으로는 실제로 실행되는지 모른다 → `--help` 를 한 번 돌린다(N3).
        (tmp_path / "wordfreq.py").write_text("import argparse\nif __name__ == '__main__':\n    argparse.ArgumentParser().parse_args()\n", encoding="utf-8")
        (tmp_path / "test_x.py").write_text("import argparse\n", encoding="utf-8")  # 테스트 파일은 후보가 아니다
        r = runner_with({"pytest": (0, "3 passed"), "help": (0, "usage: wordfreq")})
        res = run_verify(tmp_path, r)
        assert res.passed and [c.name for c in res.checks] == ["pytest", "실행 점검"] and "wordfreq.py" in res.checks[1].detail
        assert r.calls == ["pytest", "help"]
        bad = run_verify(tmp_path, runner_with({"pytest": (0, "3 passed"), "help": (1, "Traceback\nImportError: no module x")}))
        assert not bad.passed and "ImportError" in bad.checks[1].detail

    def test_no_help_check_when_ambiguous_or_no_entry_script(self, tmp_path):
        r = runner_with({"pytest": (0, "1 passed")})
        (tmp_path / "lib.py").write_text("def f(): ...\n", encoding="utf-8")  # 진입점 아님
        assert [c.name for c in run_verify(tmp_path, r).checks] == ["pytest"]
        for n in ("a.py", "b.py"):  # 진입점이 둘 이상이면 어느 것이 본체인지 알 수 없어 건너뛴다
            (tmp_path / n).write_text("import argparse\n", encoding="utf-8")
        assert [c.name for c in run_verify(tmp_path, runner_with({"pytest": (0, "1 passed")})).checks] == ["pytest"]

    def _released_repo(self, tmp_path, old_tests: str, new_tests: str):
        """v0.1 이 이미 릴리즈된 작업 폴더: 이전 태그에는 old_tests, 지금 작업 폴더에는 new_tests 가 있다."""
        ws = tmp_path / "ws"
        ensure_repo(ws)
        (ws / "tests").mkdir()
        (ws / "tests" / "test_a.py").write_text(old_tests, encoding="utf-8")
        make_release(ws, "r1", "요청", "내용", tmp_path / "log")
        (ws / "tests" / "test_a.py").write_text(new_tests, encoding="utf-8")
        return ws

    def test_regression_check_runs_previous_release_tests_and_only_warns(self, tmp_path):
        # 이전 릴리즈의 테스트를 새 코드에 돌린다. 실패해도 verify 를 막지 않고(의도한 동작 변경일 수 있다) 경고로 남긴다(N7).
        ws = self._released_repo(tmp_path, "def test_old():\n    assert 1\n", "def test_old():\n    assert 1\n")
        seen = {}

        def run(cmd, cwd, timeout):
            if ".regress_prev" in " ".join(cmd):
                seen["old"] = sorted(p.name for p in (cwd / ".regress_prev" / "tests").iterdir())
                return 1, "FAILED .regress_prev/tests/test_a.py::test_old - assert 0\n1 failed in 0.1s"
            return 0, "3 passed"

        res = run_verify(ws, run)
        assert res.passed and res.checks[-1].name == "회귀 검사" and not res.checks[-1].ok and not res.checks[-1].blocking
        assert "v0.1" in res.checks[-1].detail and "test_old" in res.checks[-1].detail
        assert "경고" in res.summary and res.summary.startswith("verify 통과")
        assert seen["old"] == ["test_a.py"] and not (ws / ".regress_prev").exists()  # 임시 폴더는 남기지 않는다
        assert res.to_dict()["checks"][-1]["blocking"] is False

    def test_regression_check_passes_and_reports_removed_tests(self, tmp_path):
        ws = self._released_repo(tmp_path, "def test_old():\n    pass\ndef test_gone():\n    pass\n", "def test_old():\n    pass\n")
        res = run_verify(ws, lambda cmd, cwd, t: (0, "2 passed"))
        reg = res.checks[-1]
        assert reg.name == "회귀 검사" and reg.ok and "test_gone" in reg.detail and "삭제" in reg.detail  # 통과해도 사라진 이전 테스트를 알린다

    def test_no_regression_check_without_a_previous_release(self, tmp_path):
        ws = tmp_path / "ws"
        ensure_repo(ws)
        (ws / "tests").mkdir()
        (ws / "tests" / "test_a.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
        assert [c.name for c in run_verify(ws, runner_with({"pytest": (0, "1 passed")})).checks] == ["pytest"]

    def test_to_dict(self, tmp_path):
        d = run_verify(tmp_path, runner_with({"pytest": (0, "1 passed")})).to_dict()
        assert d["passed"] is True and d["checks"][0]["name"] == "pytest"


class TestRelease:
    def _ws(self, tmp_path):
        ws = tmp_path / "ws"
        ensure_repo(ws)
        (ws / "app.py").write_text("print(1)\n", encoding="utf-8")
        return ws

    def test_next_version(self):
        assert next_version([]) == "v0.1"
        assert next_version(["v0.1", "v0.9", "run/x", "v1.0"]) == "v0.10"

    def test_release_tags_changelog_and_archive(self, tmp_path):
        ws = self._ws(tmp_path)
        rel = make_release(ws, "20261225-100000", "메모 앱을 만들어줘", "구현 완료\n테스트 통과", tmp_path / "log")
        assert rel["version"] == "v0.1" and tags(ws, "v") == ["v0.1"]
        changelog = (ws / "CHANGELOG.md").read_text(encoding="utf-8")
        assert changelog.startswith("# Changelog\n\n## v0.1 (") and "메모 앱을 만들어줘" in changelog and "테스트 통과" in changelog
        with zipfile.ZipFile(rel["archive"]) as z:
            names = z.namelist()
        assert "ws-v0.1/app.py" in names and "ws-v0.1/CHANGELOG.md" in names
        import subprocess
        log = subprocess.run(["git", "log", "--format=%s"], cwd=ws, capture_output=True, text=True, encoding="utf-8").stdout.split("\n")
        assert log[:2] == ["release v0.1", "run 20261225-100000: 메모 앱을 만들어줘"]  # 코드 커밋과 릴리즈 커밋이 따로다

    def test_relative_archive_dir_still_writes_the_archive(self, tmp_path, monkeypatch):
        # `run --log-dir` 를 상대 경로로 주면 git 은 작업 폴더에서 실행되므로 아카이브 경로를 절대 경로로 풀어야 한다(E6 에서 발견).
        ws = self._ws(tmp_path)
        monkeypatch.chdir(tmp_path)
        rel = make_release(ws, "r1", "요청", "내용", __import__("pathlib").Path("rel-log") / "release")
        assert (tmp_path / "rel-log" / "release" / "ws-v0.1.zip").is_file()
        assert __import__("pathlib").Path(rel["archive"]).is_absolute()

    def test_failed_release_leaves_no_tag_commit_or_changelog(self, tmp_path, monkeypatch):
        # 아카이브 단계가 실패해도 태그·릴리즈 커밋·CHANGELOG 를 남기지 않는다(N4, E6 에서 v0.1 이 남은 채 v0.2 가 생겼다).
        import sglab.release as release
        from sglab.deliverable import GitError, head
        ws = self._ws(tmp_path)
        real = release.git

        def failing(wd, *args, **kw):
            if args and args[0] == "archive":
                raise GitError("git archive 실패: 시험용")
            return real(wd, *args, **kw)

        monkeypatch.setattr(release, "git", failing)
        try:
            make_release(ws, "r1", "요청", "내용", tmp_path / "log")
            raise AssertionError("실패해야 한다")
        except GitError:
            pass
        assert tags(ws, "v") == [] and not (ws / "CHANGELOG.md").exists()
        monkeypatch.setattr(release, "git", real)
        assert make_release(ws, "r1", "요청", "내용", tmp_path / "log")["version"] == "v0.1"  # 재시도는 v0.1 부터
        assert head(ws)

    def test_same_run_released_again_reuses_the_version(self, tmp_path):
        # 같은 실행의 이어하기는 버전을 늘리지 않고 같은 릴리즈를 돌려준다(아카이브만 다시 만든다).
        ws = self._ws(tmp_path)
        first = make_release(ws, "r1", "요청", "내용", tmp_path / "log")
        __import__("os").remove(first["archive"])
        again = make_release(ws, "r1", "요청", "내용", tmp_path / "log")
        assert again["version"] == "v0.1" and again["commit"] == first["commit"] and tags(ws, "v") == ["v0.1"]
        assert __import__("pathlib").Path(again["archive"]).is_file()
        assert (ws / "CHANGELOG.md").read_text(encoding="utf-8").count("## v0.1") == 1

    def test_second_release_increments_and_prepends(self, tmp_path):
        ws = self._ws(tmp_path)
        make_release(ws, "r1", "첫 요청", "첫 내용", tmp_path / "log")
        (ws / "app.py").write_text("print(2)\n", encoding="utf-8")
        rel = make_release(ws, "r2", "둘째 요청", "둘째 내용", tmp_path / "log")
        assert rel["version"] == "v0.2" and tags(ws, "v") == ["v0.1", "v0.2"]
        text = (ws / "CHANGELOG.md").read_text(encoding="utf-8")
        assert text.index("v0.2") < text.index("v0.1") and text.count("# Changelog") == 1


class TestToolStages:
    """verify·release 는 에이전트 없이 실행기가 직접 돌린다(D37)."""

    def test_verify_failure_goes_back_to_implement_then_passes(self, tmp_path):
        from test_run import FULL, FakeAgent, FakeTools, make, run
        results = iter([False, True])

        class Flaky(FakeTools):
            def verify(self, wd, **kw):
                self.passed = next(results)
                return super().verify(wd)

        tools = Flaky()
        agent = FakeAgent({**FULL, "work:review": [{"summary": "ok", "next": "verify"}] * 2})
        trace = run(make(tmp_path, agent, tools=tools))
        assert [s.stage for s in trace.steps] == [
            "triage", "implement", "review", "verify", "implement", "review", "verify", "release_approval", "release", "handoff"]
        assert len(tools.verifies) == 2 and len(tools.releases) == 1
        assert trace.steps[3].run["tool"] == "verify" and trace.steps[3].run["data"]["passed"] is False
        assert "verify 실패" in trace.steps[3].run["summary"]

    def test_tool_stages_do_not_call_the_agent_or_cost(self, tmp_path):
        from test_run import FULL, FakeAgent, make, run
        agent = FakeAgent(FULL)
        trace = run(make(tmp_path, agent))
        assert not any(k.endswith(":verify") or k.endswith(":release") for k in agent.keys())
        assert trace.steps[3].run["costUsd"] == 0.0 and trace.steps[5].run["tool"] == "custom"
        assert trace.steps[5].run["data"]["version"] == "v0.1"

    def test_release_notes_come_from_the_approval_summary_and_archive_goes_to_the_log_dir(self, tmp_path):
        from test_run import FULL, FakeAgent, FakeTools, make, run
        tools = FakeTools()
        run(make(tmp_path, FakeAgent(FULL), tools=tools))
        rel = tools.releases[0]
        assert rel["notes"].startswith("릴리즈 노트 초안") and rel["run_id"] == "log" and rel["archive_dir"] == tmp_path / "log" / "release"

    def test_rejected_release_goes_to_handoff_without_releasing(self, tmp_path):
        from test_run import FULL, FakeAgent, FakeTools, make, run
        tools = FakeTools()
        script = {**FULL, "decide:release_approval": {"next": "handoff", "reason": "거부"}}
        trace = run(make(tmp_path, FakeAgent(script), tools=tools, gate_answers={"release_signoff": ["아직 이르다"]}))
        assert trace.status == "completed" and [s.stage for s in trace.steps][-2:] == ["release_approval", "handoff"]
        assert tools.releases == []

    def test_resume_replays_verify_and_release_without_running_them_again(self, tmp_path):
        from test_resume import make as rmake
        from test_run import FULL, FakeAgent, FakeTools, run
        from sglab.executor import load_replay
        tools = FakeTools()
        first = run(rmake(tmp_path, FakeAgent({**FULL, "work:handoff": RuntimeError_()}), tools=tools))
        assert first.status == "agent-error" and len(tools.verifies) == 1 and len(tools.releases) == 1
        tools2 = FakeTools()
        trace = run(rmake(tmp_path, FakeAgent(FULL), tools=tools2, replay=load_replay(tmp_path / "log")))
        assert trace.status == "completed"
        assert tools2.verifies == [] and tools2.releases == []  # 다시 태그하지 않는다
        assert trace.steps[5].run["replayed"] is True and trace.steps[5].run["data"]["version"] == "v0.1"


def RuntimeError_():
    from sglab.agent import AgentError
    return AgentError("agent-error", "실패")


def test_run_verify_accepts_a_relative_workdir(tmp_path, monkeypatch):
    """상대 경로 작업 폴더도 점검 도구가 같은 경로를 이중으로 해석하지 않는다(P4 실측에서 발견)."""
    (tmp_path / "ws").mkdir()
    monkeypatch.chdir(tmp_path)
    seen = []

    def runner(cmd, cwd, timeout):
        seen.append((cmd, cwd))
        return 0, "1 passed"
    run_verify(Path("ws"), runner)
    assert seen[0][1].is_absolute()
