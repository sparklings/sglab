"""실행 중인 작업의 강제 중단과 서버 재시작 뒤 정리. docs/decisions.md D45. 가짜 launcher·killer 로 시험하고, 프로세스 트리 종료만 실제 프로세스로 한다."""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode

import pytest
from test_jobs import Launcher, cfg, write_run

from sglab.jobs import JobError, JobManager, kill_tree
from sglab.runs import plan_prune, summarize_run
from sglab.server import make_server

TOKEN = "tok-123"


class Killer:
    def __init__(self):
        self.killed = []

    def __call__(self, proc):
        self.killed.append(proc)
        proc.code = 1


def mgr(tmp_path, launcher=None, killer=None):
    return JobManager(cfg(tmp_path), launcher or Launcher(), killer or Killer())


class TestCancelRunning:
    def test_running_job_is_killed_and_marked_cancelled(self, tmp_path):
        launcher, killer = Launcher(), Killer()
        jobs = mgr(tmp_path, launcher, killer)
        run_id = jobs.start("긴 요청")
        assert jobs.is_running(run_id)
        assert jobs.cancel(run_id) == "stopped"
        assert killer.killed == launcher.procs and not jobs.is_running(run_id)
        end = json.loads((tmp_path / "runs" / run_id / "job-end.json").read_text(encoding="utf-8"))
        assert end["status"] == "cancelled" and end["at"]

    def test_next_queued_job_starts_after_the_kill(self, tmp_path):
        launcher = Launcher()
        jobs = mgr(tmp_path, launcher)
        first = jobs.start("첫째")
        second = jobs.start("둘째")
        jobs.cancel(first)
        jobs.pump()
        assert [c[1].name for c in launcher.calls] == [first, second]

    def test_queued_job_is_still_removed_not_killed(self, tmp_path):
        killer = Killer()
        jobs = mgr(tmp_path, killer=killer)
        jobs.start("실행 중")
        waiting = jobs.start("대기")
        assert jobs.cancel(waiting) == "queued" and killer.killed == []

    def test_unknown_run_is_rejected(self, tmp_path):
        with pytest.raises(JobError):
            mgr(tmp_path).cancel("nope")

    def test_finished_job_cannot_be_cancelled(self, tmp_path):
        launcher = Launcher()
        jobs = mgr(tmp_path, launcher)
        run_id = jobs.start("끝날 요청")
        launcher.procs[0].code = 0
        with pytest.raises(JobError):
            jobs.cancel(run_id)

    def test_a_new_launch_clears_the_marker(self, tmp_path):
        d = write_run(tmp_path, "r1", status="step-limit", pending=False)
        (d / "job-end.json").write_text(json.dumps({"status": "cancelled", "at": "x"}), encoding="utf-8")
        jobs = mgr(tmp_path)
        jobs.resume("r1")
        assert not (d / "job-end.json").exists()


class TestStatusFromMarker:
    def test_marker_without_result_shows_cancelled(self, tmp_path):
        d = tmp_path / "r"
        d.mkdir()
        (d / "meta.json").write_text(json.dumps({"request": "q"}), encoding="utf-8")
        (d / "job-end.json").write_text(json.dumps({"status": "cancelled", "at": "t"}), encoding="utf-8")
        assert summarize_run(d).status == "cancelled"

    def test_marker_newer_than_result_wins(self, tmp_path):
        d = write_run(tmp_path, "r", status="gate-pending")
        time.sleep(0.05)
        (d / "job-end.json").write_text(json.dumps({"status": "cancelled", "at": "t"}), encoding="utf-8")
        assert summarize_run(d).status == "cancelled"

    def test_older_marker_is_ignored(self, tmp_path):
        d = tmp_path / "runs" / "r"
        d.mkdir(parents=True)
        (d / "meta.json").write_text("{}", encoding="utf-8")
        (d / "job-end.json").write_text(json.dumps({"status": "cancelled", "at": "t"}), encoding="utf-8")
        time.sleep(0.05)
        (d / "run.json").write_text(json.dumps({"status": "completed", "steps": []}), encoding="utf-8")
        assert summarize_run(d).status == "completed"

    def test_completed_run_is_never_relabelled(self, tmp_path):
        d = write_run(tmp_path, "r", status="completed", pending=False)
        time.sleep(0.05)
        (d / "job-end.json").write_text(json.dumps({"status": "cancelled", "at": "t"}), encoding="utf-8")
        assert summarize_run(d).status == "completed"

    def test_cancelled_run_is_resumable_so_prune_keeps_it(self, tmp_path):
        for name in ("a", "b"):
            d = tmp_path / "runs" / name
            d.mkdir(parents=True)
            (d / "meta.json").write_text("{}", encoding="utf-8")
        (tmp_path / "runs" / "a" / "job-end.json").write_text(json.dumps({"status": "cancelled", "at": "t"}), encoding="utf-8")
        assert plan_prune(tmp_path / "runs", 1) == []
        assert [r.id for r in plan_prune(tmp_path / "runs", 1, include_incomplete=True)] == ["a"]


class Web:
    def __init__(self, tmp_path):
        self.launcher, self.killer = Launcher(), Killer()
        self.jobs = JobManager(cfg(tmp_path), self.launcher, self.killer)
        self.server = make_server(tmp_path / "runs", "127.0.0.1", 0, jobs=self.jobs, token=TOKEN)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def req(self, method, path, fields=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = urlencode({"token": TOKEN, **(fields or {})}) if method == "POST" else None
        conn.request(method, path, body=body, headers={"Content-Type": "application/x-www-form-urlencoded"} if body else {})
        r = conn.getresponse()
        out = (r.status, dict(r.getheaders()), r.read().decode("utf-8"))
        conn.close()
        return out

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def web(tmp_path):
    w = Web(tmp_path)
    yield w
    w.close()


class TestWeb:
    def test_running_page_has_a_stop_button_and_it_kills(self, web, tmp_path):
        run_id = web.jobs.start("요청")
        (tmp_path / "runs" / run_id / "meta.json").write_text(json.dumps({"request": "요청"}), encoding="utf-8")
        html = web.req("GET", f"/runs/{run_id}")[2]
        assert f'action="/ui/runs/{run_id}/cancel"' in html and "실행 중단" in html
        code, headers, _ = web.req("POST", f"/ui/runs/{run_id}/cancel")
        assert code == 303 and web.killer.killed
        page = web.req("GET", f"/runs/{run_id}")[2]
        assert "cancelled" in page and "이어하기" in page

    def test_api_cancel_running_returns_202(self, web, tmp_path):
        run_id = web.jobs.start("요청")
        assert web.req("POST", f"/api/runs/{run_id}/cancel")[0] == 202
        assert web.killer.killed


class TestKillTree:
    def test_kills_a_real_process_and_its_child(self, tmp_path):
        child_pid = tmp_path / "child.pid"
        code = (
            "import subprocess,sys,time;"
            f"c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);open(r'{child_pid}','w').write(str(c.pid));time.sleep(60)"
        )
        p = subprocess.Popen([sys.executable, "-c", code])
        for _ in range(100):
            if child_pid.exists() and child_pid.read_text():
                break
            time.sleep(0.1)
        kill_tree(p)
        assert p.poll() is not None
        time.sleep(0.5)
        if sys.platform == "win32":  # 조건에 맞는 프로세스가 없으면 tasklist 출력에 이미지 이름(python)이 나오지 않는다
            out = subprocess.run(["tasklist", "/FI", f"PID eq {child_pid.read_text()}"], capture_output=True, text=True).stdout
            assert "python" not in out.lower()
