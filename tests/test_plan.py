"""게이트에서 계획(SPEC.md)을 보고 고치고 승인하는 흐름. docs/decisions.md D48. 파일은 sglab 이 쓰고 에이전트는 관여하지 않는다."""

from __future__ import annotations

import http.client
import json
import os
import threading
from urllib.parse import urlencode

import pytest
from test_jobs import Launcher, cfg, write_run

from sglab.jobs import JobBusy, JobError, JobManager
from sglab.server import make_server

TOKEN = "tok-123"
SPEC = "# 스펙\n\n- 카테고리를 만든다\n- 메모와 연결한다\n"


def setup(tmp_path, spec=SPEC, stage="spec", gate="schema_signoff", status="gate-pending"):
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    if spec is not None:
        (ws / "SPEC.md").write_text(spec, encoding="utf-8", newline="\n")
    d = write_run(tmp_path, "r1", status=status)
    result = json.loads((d / "run.json").read_text(encoding="utf-8"))
    result["pendingGate"] = {"gate": gate, "stage": stage, "prompt": "p", "outputs": "'approved' 또는 'revise'"}
    (d / "run.json").write_text(json.dumps(result), encoding="utf-8")
    return ws, d


class TestPlanInfo:
    def test_info_for_the_spec_gate(self, tmp_path):
        setup(tmp_path)
        assert JobManager(cfg(tmp_path), Launcher()).plan_info("r1") == {"file": "SPEC.md", "content": SPEC}

    def test_no_info_for_other_stages(self, tmp_path):
        setup(tmp_path, stage="release_approval", gate="release_signoff")
        assert JobManager(cfg(tmp_path), Launcher()).plan_info("r1") is None

    def test_no_info_without_the_file(self, tmp_path):
        setup(tmp_path, spec=None)
        assert JobManager(cfg(tmp_path), Launcher()).plan_info("r1") is None

    def test_no_info_when_not_waiting_for_a_gate(self, tmp_path):
        setup(tmp_path, status="step-limit")
        assert JobManager(cfg(tmp_path), Launcher()).plan_info("r1") is None


class TestEditPlan:
    def test_writes_the_file_records_the_edit_and_queues_the_approval(self, tmp_path):
        ws, d = setup(tmp_path)
        launcher = Launcher()
        jobs = JobManager(cfg(tmp_path), launcher)
        new = "# 스펙\n\n- 카테고리만 만든다\n"
        jobs.edit_plan("r1", new.replace("\n", "\r\n"))
        assert (ws / "SPEC.md").read_text(encoding="utf-8") == new and b"\r" not in (ws / "SPEC.md").read_bytes()
        record = json.loads((d / "plan-edits.json").read_text(encoding="utf-8"))
        assert record[0]["file"] == "SPEC.md" and record[0]["gate"] == "schema_signoff"
        assert "메모와 연결한다" in record[0]["diff"] and "카테고리만 만든다" in record[0]["diff"]
        cmd = launcher.calls[0][0]
        answer = cmd[cmd.index("--gate-answer") + 1]
        assert answer.startswith("schema_signoff=approved") and "SPEC.md" in answer and "직접 수정" in answer

    def test_unchanged_content_is_rejected(self, tmp_path):
        setup(tmp_path)
        with pytest.raises(JobError, match="바뀐 내용"):
            JobManager(cfg(tmp_path), Launcher()).edit_plan("r1", SPEC)

    def test_empty_and_huge_content_are_rejected(self, tmp_path):
        setup(tmp_path)
        jobs = JobManager(cfg(tmp_path), Launcher())
        with pytest.raises(JobError):
            jobs.edit_plan("r1", "   \n")
        with pytest.raises(JobError):
            jobs.edit_plan("r1", "가" * 300_000)

    def test_only_when_waiting_at_the_spec_gate(self, tmp_path):
        setup(tmp_path, stage="release_approval", gate="release_signoff")
        with pytest.raises(JobError):
            JobManager(cfg(tmp_path), Launcher()).edit_plan("r1", "새 내용")

    def test_missing_file_is_rejected_and_not_created(self, tmp_path):
        ws, _ = setup(tmp_path, spec=None)
        with pytest.raises(JobError, match="SPEC.md"):
            JobManager(cfg(tmp_path), Launcher()).edit_plan("r1", "새 내용")
        assert not (ws / "SPEC.md").exists()

    def test_busy_run_is_rejected_before_any_write(self, tmp_path):
        ws, _ = setup(tmp_path)
        jobs = JobManager(cfg(tmp_path), Launcher())
        jobs.start("다른 실행")
        jobs.answer_gate("r1", "approved")  # 이미 대기열에 들어갔다
        with pytest.raises(JobBusy):
            jobs.edit_plan("r1", "새 내용")
        assert (ws / "SPEC.md").read_text(encoding="utf-8") == SPEC

    @pytest.mark.skipif(os.name == "nt", reason="Windows 에서는 심볼릭 링크 권한이 필요하다")
    def test_symlinked_spec_is_refused(self, tmp_path):
        ws, _ = setup(tmp_path)
        outside = tmp_path / "outside.md"
        outside.write_text("x", encoding="utf-8")
        (ws / "SPEC.md").unlink()
        (ws / "SPEC.md").symlink_to(outside)
        with pytest.raises(JobError):
            JobManager(cfg(tmp_path), Launcher()).edit_plan("r1", "새 내용")
        assert outside.read_text(encoding="utf-8") == "x"


class Web:
    def __init__(self, tmp_path, control=True):
        self.tmp = tmp_path
        self.launcher = Launcher()
        self.jobs = JobManager(cfg(tmp_path), self.launcher) if control else None
        self.server = make_server(tmp_path / "runs", "127.0.0.1", 0, jobs=self.jobs, token=TOKEN)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def req(self, method, path, fields=None, token=TOKEN, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = raw if raw is not None else (urlencode({"token": token, **(fields or {})}) if method == "POST" else None)
        c.request(method, path, body=body, headers={"Content-Type": "application/x-www-form-urlencoded"} if body is not None else {})
        r = c.getresponse()
        out = (r.status, dict(r.getheaders()), r.read().decode("utf-8"))
        c.close()
        return out

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def web(tmp_path):
    setup(tmp_path)
    w = Web(tmp_path)
    yield w
    w.close()


class TestWeb:
    def test_gate_page_has_approve_revise_and_edit_forms(self, web):
        html = web.req("GET", "/runs/r1")[2]
        assert 'name="answer" value="approved"' in html            # 승인 버튼
        assert 'name="prefix" value="revise: "' in html            # 수정 요청 폼
        assert 'action="/ui/runs/r1/plan"' in html and "카테고리를 만든다" in html  # SPEC.md 직접 수정 폼

    def test_spec_text_in_the_editor_is_escaped(self, web, tmp_path):
        (tmp_path / "ws" / "SPEC.md").write_text("</textarea><script>alert(1)</script>", encoding="utf-8")
        html = web.req("GET", "/runs/r1")[2]
        assert "<script>alert(1)</script>" not in html and "&lt;/textarea&gt;" in html

    def test_revise_form_prefixes_the_answer(self, web):
        code, _, _ = web.req("POST", "/ui/runs/r1/gate", {"answer": "카테고리 이름은 중복 허용", "prefix": "revise: "})
        assert code == 303
        cmd = web.launcher.calls[0][0]
        assert cmd[cmd.index("--gate-answer") + 1] == "schema_signoff=revise: 카테고리 이름은 중복 허용"

    def test_unknown_prefix_is_ignored(self, web):
        web.req("POST", "/ui/runs/r1/gate", {"answer": "x", "prefix": "rm -rf "})
        cmd = web.launcher.calls[0][0]
        assert cmd[cmd.index("--gate-answer") + 1] == "schema_signoff=x"

    def test_plan_post_saves_and_approves(self, web, tmp_path):
        new = "# 새 스펙\n" + "가" * 20000  # 폼 인코딩하면 64KiB 를 넘는 본문도 받는다
        code, _, _ = web.req("POST", "/ui/runs/r1/plan", {"content": new})
        assert code == 303 and (tmp_path / "ws" / "SPEC.md").read_text(encoding="utf-8") == new
        assert web.launcher.calls and "schema_signoff=approved" in " ".join(web.launcher.calls[0][0])

    def test_plan_post_needs_token(self, web, tmp_path):
        assert web.req("POST", "/ui/runs/r1/plan", {"content": "새"}, token="bad")[0] == 403
        assert (tmp_path / "ws" / "SPEC.md").read_text(encoding="utf-8") == SPEC

    def test_api_get_and_post_plan(self, web):
        code, _, body = web.req("GET", "/api/runs/r1/plan")
        assert code == 200 and json.loads(body) == {"file": "SPEC.md", "content": SPEC}
        assert web.req("POST", "/api/runs/r1/plan", {"content": "# 바꿈"})[0] == 202

    def test_plan_error_goes_back_with_a_message(self, web):
        code, headers, _ = web.req("POST", "/ui/runs/r1/plan", {"content": SPEC})
        assert code == 303 and "msg=" in headers["Location"]

    def test_too_large_plan_is_413(self, web):
        assert web.req("POST", "/ui/runs/r1/plan", raw="token=x&content=" + "a" * 1_100_000)[0] == 413

    def test_read_only_server_has_no_plan_editor(self, tmp_path):
        setup(tmp_path)
        w = Web(tmp_path, control=False)
        try:
            assert 'action="/ui/runs/r1/plan"' not in w.req("GET", "/runs/r1")[2]
            assert w.req("POST", "/api/runs/r1/plan", {"content": "x"})[0] == 403
        finally:
            w.close()
