"""변경 보기(P7): 실행이 결과물에 만든 변경을 파일 목록과 diff 로 보여준다. 실제 git 을 쓰고 에이전트는 부르지 않는다."""

import json
import subprocess
import threading
import http.client

import pytest
from test_jobs import Launcher, cfg

from sglab import changes
from sglab.deliverable import ensure_repo, git as sglab_git, head
from sglab.jobs import JobManager
from sglab.server import make_server


def git(wd, *args):
    sglab_git(wd, *args)  # sglab 이 결과물을 커밋하는 것과 같은 설정(autocrlf=false)으로 커밋한다


@pytest.fixture
def repo(tmp_path):
    wd = tmp_path / "wd"
    ensure_repo(wd)
    (wd / "app.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    (wd / "old.txt").write_text("bye\n", encoding="utf-8")
    git(wd, "add", "-A")
    git(wd, "commit", "-qm", "base")
    return wd


class TestEmptyTree:
    def test_constant_is_the_real_empty_tree(self, tmp_path):
        ensure_repo(tmp_path)
        out = subprocess.run(["git", "hash-object", "-t", "tree", "--stdin"], cwd=tmp_path, input="", capture_output=True, text=True).stdout.strip()
        assert out == changes.EMPTY_TREE


class TestWorktree:
    def test_modified_added_deleted_and_untracked(self, repo):
        base = head(repo)
        (repo / "app.py").write_text("a = 1\nb = 3\nc = 4\n", encoding="utf-8")
        (repo / "old.txt").unlink()
        (repo / "new.txt").write_text("hello\nworld\n", encoding="utf-8")
        r = changes.run_changes(repo, base, None)
        by = {f["path"]: f for f in r["files"]}
        assert r["mode"] == "worktree" and r["fileCount"] == 3
        assert by["app.py"]["status"] == "modified" and by["app.py"]["added"] == 2 and by["app.py"]["deleted"] == 1
        assert by["old.txt"]["status"] == "deleted" and by["old.txt"]["deleted"] == 1
        assert by["new.txt"]["status"] == "added" and by["new.txt"]["added"] == 2 and "+hello" in by["new.txt"]["diff"]
        assert r["added"] == 4 and r["deleted"] == 2
        assert "-b = 2" in by["app.py"]["diff"] and "+b = 3" in by["app.py"]["diff"]

    def test_ignored_files_are_not_listed(self, repo):
        (repo / "x.db").write_text("data", encoding="utf-8")  # .gitignore 의 *.db
        assert changes.run_changes(repo, head(repo), None)["files"] == []

    def test_does_not_touch_the_index_or_working_tree(self, repo):
        (repo / "new.txt").write_text("n\n", encoding="utf-8")
        changes.run_changes(repo, head(repo), None)
        status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout
        assert status.strip() == "?? new.txt"  # 추적 의도(intent-to-add) 같은 흔적을 남기지 않는다

    def test_no_commit_yet_everything_is_new(self, tmp_path):
        ensure_repo(tmp_path)
        (tmp_path / "a.py").write_text("x\n", encoding="utf-8")
        r = changes.run_changes(tmp_path, None, None)
        assert [f["path"] for f in r["files"] if f["path"] == "a.py"] and all(f["status"] == "added" for f in r["files"])


class TestCommitMode:
    def test_between_base_and_commit(self, repo):
        base = head(repo)
        (repo / "app.py").write_text("a = 9\nb = 2\n", encoding="utf-8")
        git(repo, "commit", "-qam", "run")
        r = changes.run_changes(repo, base, head(repo))
        assert r["mode"] == "commit" and [f["path"] for f in r["files"]] == ["app.py"] and r["files"][0]["status"] == "modified"

    def test_first_commit_has_no_base(self, tmp_path):
        ensure_repo(tmp_path)
        (tmp_path / "a.py").write_text("x\n", encoding="utf-8")
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-qm", "first")
        r = changes.run_changes(tmp_path, None, head(tmp_path))
        assert {f["path"] for f in r["files"]} == {"a.py", ".gitignore"} and r["added"] >= 1


class TestLimits:
    def test_binary_files_have_no_diff(self, repo):
        (repo / "img.bin").write_bytes(b"\x00\x01\x02" * 10)
        f = next(x for x in changes.run_changes(repo, head(repo), None)["files"] if x["path"] == "img.bin")
        assert f["binary"] and f["diff"] == ""

    def test_long_file_diff_is_cut_and_flagged(self, repo):
        (repo / "big.txt").write_text("x" * 50 + "\n" * 1 + "y\n" * 6000, encoding="utf-8")
        r = changes.run_changes(repo, head(repo), None, max_file_chars=500)
        f = next(x for x in r["files"] if x["path"] == "big.txt")
        assert f["truncated"] and len(f["diff"]) <= 600 and r["truncated"]

    def test_file_count_cap(self, repo):
        for i in range(8):
            (repo / f"f{i}.txt").write_text("x\n", encoding="utf-8")
        r = changes.run_changes(repo, head(repo), None, max_files=3)
        assert len(r["files"]) == 3 and r["fileCount"] == 8 and r["truncated"]

    def test_summary_only_skips_diff_text(self, repo):
        (repo / "new.txt").write_text("n\n", encoding="utf-8")
        r = changes.run_changes(repo, head(repo), None, with_diff=False)
        assert r["fileCount"] == 1 and all("diff" not in f or f["diff"] == "" for f in r["files"])


def serve(tmp_path):
    jobs = JobManager(cfg(tmp_path), Launcher())
    server = make_server(tmp_path / "runs", "127.0.0.1", 0, jobs=jobs, token="tok")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def get(server, path):
    c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    c.request("GET", path)
    r = c.getresponse()
    return r.status, r.read().decode("utf-8")


class TestServer:
    def make_run(self, tmp_path, repo, *, status, commit=None, base=None):
        d = tmp_path / "runs" / "20261226-100000"
        d.mkdir(parents=True)
        (d / "meta.json").write_text(json.dumps({"request": "r", "workdir": str(repo), "baseCommit": base}), encoding="utf-8")
        run = {"status": status, "steps": [], "run": {"totalCostUsd": 0, "agentCalls": 0}}
        if commit:
            run["deliverable"] = {"commit": commit, "tag": "run/20261226-100000"}
        if status == "gate-pending":
            run["pendingGate"] = {"gate": "release_signoff", "stage": "release_approval", "prompt": "p", "outputs": "o"}
        (d / "run.json").write_text(json.dumps(run), encoding="utf-8")

    def test_api_and_page_show_pending_changes_at_the_gate(self, tmp_path, repo):
        base = head(repo)
        (repo / "app.py").write_text("a = 1\nb = <script>\n", encoding="utf-8")
        self.make_run(tmp_path, repo, status="gate-pending", base=base)
        server = serve(tmp_path)
        try:
            code, body = get(server, "/api/runs/20261226-100000/changes")
            data = json.loads(body)
            assert code == 200 and data["mode"] == "worktree" and data["files"][0]["path"] == "app.py"
            code, html = get(server, "/runs/20261226-100000/changes")
            assert code == 200 and "app.py" in html and "&lt;script&gt;" in html and "<script>" not in html.replace("<script src", "")  # 이스케이프
            code, page = get(server, "/runs/20261226-100000")
            assert "변경 보기" in page and "1개 파일" in page
        finally:
            server.shutdown()

    def test_completed_run_uses_its_commit(self, tmp_path, repo):
        base = head(repo)
        (repo / "app.py").write_text("a = 7\n", encoding="utf-8")
        git(repo, "commit", "-qam", "run")
        self.make_run(tmp_path, repo, status="completed", commit=head(repo), base=base)
        (repo / "later.txt").write_text("나중에 생긴 것\n", encoding="utf-8")  # 이 실행의 변경이 아니다
        server = serve(tmp_path)
        try:
            data = json.loads(get(server, "/api/runs/20261226-100000/changes")[1])
            assert data["mode"] == "commit" and [f["path"] for f in data["files"]] == ["app.py"]
        finally:
            server.shutdown()

    def test_unfinished_failed_run_has_no_changes_view(self, tmp_path, repo):
        self.make_run(tmp_path, repo, status="agent-error", base=head(repo))
        server = serve(tmp_path)
        try:
            assert get(server, "/api/runs/20261226-100000/changes")[0] == 404
        finally:
            server.shutdown()

    def test_missing_workdir_is_404_not_500(self, tmp_path, repo):
        self.make_run(tmp_path, tmp_path / "gone", status="completed", commit="abc")
        server = serve(tmp_path)
        try:
            assert get(server, "/api/runs/20261226-100000/changes")[0] == 404
        finally:
            server.shutdown()
