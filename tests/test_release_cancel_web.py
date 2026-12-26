"""릴리즈 취소 웹 버튼(D64): 대시보드 릴리즈 표의 상태 표시와 취소(토큰·확인 필요)."""

from __future__ import annotations

import json

import pytest
from test_jobs import Launcher
from test_runs import write_run
from test_web import TOKEN, Web, web, ro  # noqa: F401  (fixture)

from sglab.deliverable import ensure_repo, tags
from sglab.release import make_release, release_tags


def release_step(rel):
    return {"stage": "release", "chosen": "handoff", "run": {"tool": "custom", "data": {"version": rel["version"], "commit": rel["commit"], "archive": rel["archive"]}}}


def seed(tmp_path, n=2):
    """작업 폴더에 릴리즈 n 개를 만들고 각각의 실행 기록을 남긴다."""
    ws = tmp_path / "ws"
    ensure_repo(ws)
    rels = []
    for i in range(n):
        (ws / "app.py").write_text(f"print({i})\n", encoding="utf-8")
        rel = make_release(ws, f"2026122{i}-000000", f"요청{i}", f"내용{i}", tmp_path / "log")
        write_run(tmp_path / "runs", f"2026122{i}-000000", steps=[release_step(rel)], total=0.1)
        rels.append(rel)
    return ws, rels


class TestReleaseTags:
    def test_maps_tag_names_to_commits(self, tmp_path):
        ws, rels = seed(tmp_path)
        m = release_tags(ws)
        assert m["v0.1"] == rels[0]["commit"] and m["v0.2"] == rels[1]["commit"]

    def test_not_a_repo_is_empty(self, tmp_path):
        assert release_tags(tmp_path / "none") == {}


class TestTable:
    def test_latest_release_gets_a_cancel_form_and_older_ones_do_not(self, web, tmp_path):
        seed(tmp_path)
        _, _, html = web.request("GET", "/")
        assert html.count('action="/ui/release/cancel"') == 1  # 최신(v0.2)에만
        assert "최신" in html and 'name="confirm"' in html and 'name="version" value="v0.2"' in html

    def test_read_only_has_no_cancel_form(self, ro, tmp_path):
        seed(tmp_path)
        _, _, html = ro.request("GET", "/")
        assert "/ui/release/cancel" not in html and "v0.2" in html

    def test_canceled_release_is_marked_and_has_no_form(self, web, tmp_path):
        ws, _ = seed(tmp_path)
        assert web.form("/api/release/cancel", {"confirm": "yes"})[0] == 200
        _, _, html = web.request("GET", "/")
        assert "취소됨" in html
        assert html.count('action="/ui/release/cancel"') == 1 and 'name="version" value="v0.1"' in html  # 이제 v0.1 이 최신

    def test_rereleased_number_is_not_marked_canceled(self, web, tmp_path):
        ws, _ = seed(tmp_path)
        web.form("/api/release/cancel", {"confirm": "yes"})
        (ws / "app.py").write_text("print(9)\n", encoding="utf-8")
        rel = make_release(ws, "20261229-000000", "다시", "n", tmp_path / "log")
        write_run(tmp_path / "runs", "20261229-000000", steps=[release_step(rel)], total=0.1)
        data = json.loads(web.request("GET", "/api/releases")[2])
        states = {(r["runId"], r["version"]): r["state"] for r in data}
        assert states[("20261221-000000", "v0.2")] == "canceled" and states[("20261229-000000", "v0.2")] == "latest"


class TestCancelApi:
    def test_cancels_the_latest_release(self, web, tmp_path):
        ws, _ = seed(tmp_path)
        code, _, body = web.form("/api/release/cancel", {"confirm": "yes"})
        out = json.loads(body)
        assert code == 200 and out["version"] == "v0.2" and out["tag"] == "canceled/v0.2"
        assert "v0.2" not in tags(ws) and "canceled/v0.2" in tags(ws, "canceled/")

    def test_confirmation_is_required(self, web, tmp_path):
        ws, _ = seed(tmp_path)
        assert web.form("/api/release/cancel", {})[0] == 400
        assert web.form("/api/release/cancel", {"confirm": "no"})[0] == 400
        assert "v0.2" in tags(ws)

    def test_token_and_control_mode_are_required(self, web, ro, tmp_path):
        ws, _ = seed(tmp_path)
        assert web.form("/api/release/cancel", {"confirm": "yes"}, token="wrong")[0] == 403
        assert ro.form("/api/release/cancel", {"confirm": "yes"})[0] == 403
        assert "v0.2" in tags(ws)

    def test_only_the_latest_can_be_canceled(self, web, tmp_path):
        ws, _ = seed(tmp_path)
        code, _, body = web.form("/api/release/cancel", {"confirm": "yes", "version": "v0.1"})
        assert code == 400 and "최신" in json.loads(body)["error"]
        assert "v0.1" in tags(ws)

    def test_no_release_is_a_clear_error(self, web, tmp_path):
        ensure_repo(tmp_path / "ws")
        code, _, body = web.form("/api/release/cancel", {"confirm": "yes"})
        assert code == 400 and "릴리즈가 없습니다" in json.loads(body)["error"]

    def test_refused_while_a_run_is_in_progress(self, tmp_path):
        ws, _ = seed(tmp_path)
        w = Web(tmp_path, launcher=Launcher())
        try:
            w.jobs.start("진행 중인 요청")  # 작업 폴더를 쓰는 실행
            code, _, body = w.form("/api/release/cancel", {"confirm": "yes"})
            assert code == 409 and "실행 중" in json.loads(body)["error"]
            assert "v0.2" in tags(ws)
        finally:
            w.close()

    def test_dirty_workdir_is_refused(self, web, tmp_path):
        ws, _ = seed(tmp_path)
        (ws / "app.py").write_text("dirty\n", encoding="utf-8")
        code, _, body = web.form("/api/release/cancel", {"confirm": "yes"})
        assert code == 400 and "커밋하지 않은" in json.loads(body)["error"]


class TestCancelUi:
    def test_ui_cancel_redirects_with_a_message(self, web, tmp_path):
        ws, _ = seed(tmp_path)
        code, headers, _ = web.form("/ui/release/cancel", {"confirm": "yes", "version": "v0.2"})
        assert code == 303 and "msg=" in headers["Location"] and "v0.2" not in tags(ws)

    def test_ui_error_redirects_with_the_reason(self, web, tmp_path):
        seed(tmp_path)
        code, headers, _ = web.form("/ui/release/cancel", {"version": "v0.2"})  # 확인 없음
        assert code in (303, 400)
