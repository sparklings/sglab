"""결과물(프로젝트) 개념(D69): `workspace/<이름>/` 여러 개 중 고르고 만든다. 가짜 실행기만 쓴다."""

import json
import subprocess

import pytest
from test_jobs import FACTORY, Launcher, write_run
from test_web import TOKEN, Web

from sglab import projects
from sglab.deliverable import dirty_files, ensure_repo
from sglab.jobs import ControlConfig, JobError, JobManager


def pcfg(tmp_path, **kw):
    root = tmp_path / "ws"
    root.mkdir(exist_ok=True)
    return ControlConfig(factory=FACTORY, workdir=root, log_dir=tmp_path / "runs", root=root, **kw)


class TestNames:
    @pytest.mark.parametrize("name", ["blog", "inventory-api", "a1", "x_y", "a" * 40])
    def test_valid(self, name):
        assert projects.valid_name(name)

    @pytest.mark.parametrize("name", ["", "../x", "A", "a b", ".hidden", "_x", "a/b", "a\\b", "a" * 41, "한글", "-x"])
    def test_invalid(self, name):
        assert not projects.valid_name(name)


class TestFolders:
    def test_list_only_valid_dirs(self, tmp_path):
        (tmp_path / "blog").mkdir()
        (tmp_path / "api").mkdir()
        (tmp_path / ".venv").mkdir()
        (tmp_path / "_old").mkdir()
        (tmp_path / "README.md").write_text("x", encoding="utf-8")
        (tmp_path / "Bad Name").mkdir()
        assert projects.list_projects(tmp_path) == ["api", "blog"]

    def test_dir_rejects_traversal_and_missing(self, tmp_path):
        with pytest.raises(projects.ProjectError):
            projects.project_dir(tmp_path, "../x")
        with pytest.raises(projects.ProjectError):
            projects.project_dir(tmp_path, "nope")

    def test_create_makes_folder_and_rejects_duplicates(self, tmp_path):
        d = projects.create(tmp_path, "blog")
        assert d == (tmp_path / "blog").resolve() and d.is_dir()
        with pytest.raises(projects.ProjectError):
            projects.create(tmp_path, "blog")

    def test_legacy_deliverable_root_detected(self, tmp_path):
        assert projects.is_deliverable(tmp_path) is False
        (tmp_path / "app.py").write_text("x", encoding="utf-8")
        assert projects.is_deliverable(tmp_path) is True

    def test_git_root_is_a_deliverable(self, tmp_path):
        (tmp_path / ".git").mkdir()
        assert projects.is_deliverable(tmp_path) is True

    def test_info_reports_latest_release_and_leftovers(self, tmp_path):
        wd = projects.create(tmp_path, "blog")
        ensure_repo(wd)
        (wd / "a.txt").write_text("1", encoding="utf-8")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A"], cwd=wd, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c"], cwd=wd, check=True)
        subprocess.run(["git", "tag", "v0.2"], cwd=wd, check=True)
        (wd / "b.txt").write_text("2", encoding="utf-8")
        info = projects.info(tmp_path, "blog")
        assert info["name"] == "blog" and info["release"] == "v0.2" and info["leftovers"] == 1


class TestDirty:
    def test_clean_repo_and_fresh_folder_are_not_dirty(self, tmp_path):
        ensure_repo(tmp_path)  # .gitignore 만 있고 커밋이 없다 = 새 결과물
        assert dirty_files(tmp_path) == []

    def test_uncommitted_changes_listed_after_a_commit(self, tmp_path):
        ensure_repo(tmp_path)
        (tmp_path / "a.txt").write_text("1", encoding="utf-8")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A"], cwd=tmp_path, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c"], cwd=tmp_path, check=True)
        (tmp_path / "SPEC.md").write_text("흔적", encoding="utf-8")
        assert dirty_files(tmp_path) == ["SPEC.md"]


class TestJobs:
    def test_start_needs_a_project(self, tmp_path):
        jobs = JobManager(pcfg(tmp_path), Launcher())
        with pytest.raises(JobError, match="결과물"):
            jobs.start("요청")

    def test_start_runs_in_the_project_folder(self, tmp_path):
        launcher = Launcher()
        jobs = JobManager(pcfg(tmp_path), launcher)
        jobs.create_project("blog")
        jobs.start("요청")
        cmd = launcher.calls[0][0]
        assert cmd[cmd.index("--workdir") + 1] == str((tmp_path / "ws" / "blog").resolve())

    def test_start_in_another_project_does_not_switch_the_view(self, tmp_path):
        launcher = Launcher()
        jobs = JobManager(pcfg(tmp_path), launcher)
        jobs.create_project("blog")
        projects.create(tmp_path / "ws", "api")
        jobs.start("요청", project="api")
        cmd = launcher.calls[0][0]
        assert cmd[cmd.index("--workdir") + 1].endswith("api") and jobs.current_project == "blog"

    def test_unknown_or_unsafe_project_is_rejected(self, tmp_path):
        jobs = JobManager(pcfg(tmp_path), Launcher())
        jobs.create_project("blog")
        for bad in ("nope", "../x", "a b"):
            with pytest.raises(JobError):
                jobs.start("요청", project=bad)

    def test_selection_is_remembered_across_restarts(self, tmp_path):
        jobs = JobManager(pcfg(tmp_path), Launcher())
        jobs.create_project("blog")
        jobs.create_project("api")
        jobs.select_project("blog")
        again = JobManager(pcfg(tmp_path), Launcher())
        assert again.current_project == "blog" and again.config.workdir == (tmp_path / "ws" / "blog").resolve()

    def test_config_workdir_follows_the_selection(self, tmp_path):
        jobs = JobManager(pcfg(tmp_path), Launcher())
        jobs.create_project("blog")
        jobs.create_project("api")
        assert jobs.config.workdir.name == "api" and jobs.current_project == "api"
        jobs.select_project("blog")
        assert jobs.config.workdir.name == "blog"

    def test_first_existing_project_is_chosen_when_nothing_remembered(self, tmp_path):
        (tmp_path / "ws").mkdir()
        projects.create(tmp_path / "ws", "zeta")
        projects.create(tmp_path / "ws", "alpha")
        assert JobManager(pcfg(tmp_path), Launcher()).current_project == "alpha"

    def test_legacy_single_workdir_mode_is_unchanged(self, tmp_path):
        launcher = Launcher()
        c = ControlConfig(factory=FACTORY, workdir=tmp_path / "ws", log_dir=tmp_path / "runs")
        jobs = JobManager(c, launcher)
        assert jobs.projects_enabled is False
        jobs.start("요청")
        cmd = launcher.calls[0][0]
        assert cmd[cmd.index("--workdir") + 1] == str(tmp_path / "ws")

    def test_plan_is_read_from_the_runs_own_project(self, tmp_path):
        jobs = JobManager(pcfg(tmp_path), Launcher())
        jobs.create_project("blog")
        other = projects.create(tmp_path / "ws", "api")
        (other / "SPEC.md").write_text("api 스펙", encoding="utf-8")
        d = write_run(tmp_path, "20261226-100000")
        (d / "meta.json").write_text(json.dumps({"root": str(FACTORY), "request": "r", "workdir": str(other)}), encoding="utf-8")
        info = jobs.plan_info("20261226-100000")
        assert info and info["content"] == "api 스펙"  # 현재 보는 결과물(blog)이 아니라 실행의 결과물


class TestWeb:
    @pytest.fixture
    def web(self, tmp_path):
        w = ProjWeb(tmp_path, Launcher())
        yield w
        w.close()

    def test_api_lists_projects_with_current(self, web):
        web.form("/api/projects/create", {"name": "blog"})
        code, _, body = web.request("GET", "/api/projects")
        data = json.loads(body)
        assert code == 200 and data["enabled"] and data["current"] == "blog" and [p["name"] for p in data["projects"]] == ["blog"]

    def test_create_and_select_need_the_token(self, web):
        code, _, _ = web.form("/api/projects/create", {"name": "blog"}, token="wrong")
        assert code == 403 and web.jobs.projects_enabled and not projects.list_projects(web.jobs.config.root)

    def test_select_switches_current(self, web):
        web.form("/api/projects/create", {"name": "blog"})
        web.form("/api/projects/create", {"name": "api"})
        code, _, _ = web.form("/api/projects/select", {"name": "blog"})
        assert code == 200 and web.jobs.current_project == "blog"

    def test_bad_names_are_400(self, web):
        code, _, body = web.form("/api/projects/create", {"name": "../evil"})
        assert code == 400 and "이름" in body

    def test_run_goes_to_the_chosen_project(self, web):
        web.form("/api/projects/create", {"name": "blog"})
        code, _, _ = web.form("/api/runs", {"request": "글 목록", "project": "blog"})
        cmd = web.launcher.calls[0][0]
        assert code == 201 and cmd[cmd.index("--workdir") + 1].endswith("blog")

    def test_dashboard_shows_project_panel_and_blocks_runs_without_project(self, web):
        _, _, html = web.request("GET", "/")
        assert "결과물" in html and "먼저 결과물을" in html
        web.form("/api/projects/create", {"name": "blog"})
        _, _, html = web.request("GET", "/")
        assert "blog" in html and 'name="project"' in html

    def test_leftovers_are_flagged_on_the_panel(self, web, tmp_path):
        web.form("/api/projects/create", {"name": "blog"})
        wd = tmp_path / "ws" / "blog"
        ensure_repo(wd)
        (wd / "a.txt").write_text("1", encoding="utf-8")
        for args in (["add", "-A"], ["commit", "-qm", "c"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=wd, check=True)
        (wd / "SPEC.md").write_text("흔적", encoding="utf-8")
        _, _, html = web.request("GET", "/")
        assert "커밋되지 않은 변경 1개" in html

    def test_read_only_dashboard_has_no_project_forms(self, tmp_path):
        w = ProjWeb(tmp_path, Launcher(), control=False)
        try:
            _, _, html = w.request("GET", "/")
            assert "/ui/projects/create" not in html
        finally:
            w.close()


class ProjWeb(Web):
    """프로젝트 모드로 띄운 웹(Web 의 기본 설정은 단일 작업 폴더)."""

    def __init__(self, tmp_path, launcher, control=True):
        import threading

        from sglab.server import make_server

        self.launcher = launcher
        self.jobs = JobManager(pcfg(tmp_path), launcher) if control else None
        self.server = make_server(tmp_path / "runs", "127.0.0.1", 0, jobs=self.jobs, token=TOKEN)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


class TestRunWarning:
    def test_run_warns_about_uncommitted_leftovers(self, tmp_path, monkeypatch, capsys):
        import sys
        from pathlib import Path

        from sglab.cli import main
        fake = Path(__file__).parent / "fixtures" / "fake_claude.py"
        monkeypatch.setenv("SGLAB_AGENT_COMMAND", json.dumps([sys.executable, str(fake)]))
        script = tmp_path / "script.json"
        script.write_text(json.dumps({"work:triage": {"structured": {"summary": "x", "next": "handoff"}}, "work:handoff": {"structured": {"summary": "y"}}}), encoding="utf-8")
        monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(script))
        ws = tmp_path / "ws"
        ensure_repo(ws)
        (ws / "a.txt").write_text("1", encoding="utf-8")
        for args in (["add", "-A"], ["commit", "-qm", "c"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=ws, check=True)
        (ws / "SPEC.md").write_text("흔적", encoding="utf-8")
        assert main(["run", str(FACTORY), "--request", "질문", "--workdir", str(ws), "--log-dir", str(tmp_path / "runs"), "--yes", "--format", "json", "--model", "m"]) == 0
        err = capsys.readouterr().err
        assert "커밋되지 않은 변경 1개" in err and "SPEC.md" in err
