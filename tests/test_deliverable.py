"""산출물(작업 폴더) git 저장소화 테스트. docs/decisions.md D36. 실제 git 만 쓰고 claude 는 부르지 않는다."""

from __future__ import annotations

import subprocess

import pytest

from sglab.deliverable import commit_all, ensure_repo, head, snapshot, tags


def git(ws, *args) -> str:
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


class TestEnsureRepo:
    def test_creates_repo_and_gitignore_for_new_folder(self, tmp_path):
        ws = tmp_path / "ws"
        ensure_repo(ws)
        assert (ws / ".git").is_dir()
        ignore = (ws / ".gitignore").read_text(encoding="utf-8")
        assert ".venv/" in ignore and "__pycache__/" in ignore and "*.db" in ignore

    def test_keeps_existing_repo_and_gitignore(self, tmp_path):
        ws = tmp_path / "ws"
        ensure_repo(ws)
        (ws / ".gitignore").write_text("mine\n", encoding="utf-8")
        ensure_repo(ws)
        assert (ws / ".gitignore").read_text(encoding="utf-8") == "mine\n"

    def test_head_is_none_before_first_commit(self, tmp_path):
        ensure_repo(tmp_path / "ws")
        assert head(tmp_path / "ws") is None


class TestSnapshot:
    def test_commits_changes_and_tags_the_run(self, tmp_path):
        ws = tmp_path / "ws"
        ensure_repo(ws)
        (ws / "app.py").write_text("print(1)\n", encoding="utf-8")
        (ws / "memo.db").write_text("x", encoding="utf-8")  # 무시 대상
        snap = snapshot(ws, "20261225-100000", "메모 앱을 만들어줘\n둘째 줄")
        assert snap["commit"] == head(ws) and snap["tag"] == "run/20261225-100000" and snap["changedFiles"] >= 1
        assert snap["base"] is None
        assert "app.py" in git(ws, "ls-files") and "memo.db" not in git(ws, "ls-files")
        assert git(ws, "log", "-1", "--format=%s") == "run 20261225-100000: 메모 앱을 만들어줘"

    def test_second_run_records_base_and_nothing_to_commit_keeps_head(self, tmp_path):
        ws = tmp_path / "ws"
        ensure_repo(ws)
        (ws / "a.txt").write_text("1", encoding="utf-8")
        first = snapshot(ws, "r1", "첫 요청")
        again = snapshot(ws, "r2", "변경 없는 요청")
        assert again["base"] == first["commit"] and again["commit"] == first["commit"] and again["changedFiles"] == 0
        assert again["tag"] == "run/r2"
        (ws / "a.txt").write_text("2", encoding="utf-8")
        third = snapshot(ws, "r3", "수정")
        assert third["base"] == first["commit"] and third["commit"] != first["commit"]

    def test_retag_same_run_is_idempotent(self, tmp_path):
        ws = tmp_path / "ws"
        ensure_repo(ws)
        (ws / "a.txt").write_text("1", encoding="utf-8")
        snapshot(ws, "r1", "q")
        snapshot(ws, "r1", "q")  # 이어하기로 다시 끝나는 경우
        assert tags(ws, "run/") == ["run/r1"]

    def test_empty_folder_commits_only_gitignore(self, tmp_path):
        ws = tmp_path / "ws"
        ensure_repo(ws)
        snap = snapshot(ws, "r1", "q")
        assert snap["changedFiles"] == 1 and git(ws, "ls-files") == ".gitignore"


class TestCommitAll:
    def test_returns_none_when_clean(self, tmp_path):
        ws = tmp_path / "ws"
        ensure_repo(ws)
        assert commit_all(ws, "처음") == 1  # .gitignore
        assert commit_all(ws, "msg") is None

    def test_missing_git_raises_clear_error(self, tmp_path, monkeypatch):
        from sglab import deliverable
        monkeypatch.setattr(deliverable.shutil, "which", lambda name: None)
        with pytest.raises(deliverable.GitError):
            ensure_repo(tmp_path / "ws")
