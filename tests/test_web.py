"""대시보드(S4)와 웹 UI(S5): 화면, POST 보안, 실행 제어. docs/decisions.md D39, D40."""

from __future__ import annotations

import http.client
import json
import re
import threading
from urllib.parse import urlencode

import pytest
from test_jobs import FACTORY, Launcher, cfg, write_run
from test_runs import LOOP, write_run as write_summary_run

from sglab.cli import main
from sglab.jobs import JobManager
from sglab.server import make_server

TOKEN = "tok-123"


class Web:
    def __init__(self, tmp_path, control=True, launcher=None):
        self.launcher = launcher or Launcher()
        self.jobs = JobManager(cfg(tmp_path), self.launcher) if control else None
        self.server = make_server(tmp_path / "runs", "127.0.0.1", 0, jobs=self.jobs, token=TOKEN)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def request(self, method, path, body=None, headers=None, ctype=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        if body is not None:
            hdrs["Content-Type"] = ctype or "application/x-www-form-urlencoded"
        conn.request(method, path, body=body, headers=hdrs)
        r = conn.getresponse()
        data = r.read().decode("utf-8")
        out = (r.status, dict(r.getheaders()), data)
        conn.close()
        return out

    def form(self, path, fields, token=TOKEN, headers=None):
        data = {"token": token, **fields} if token is not None else dict(fields)
        return self.request("POST", path, urlencode(data), headers)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def web(tmp_path):
    w = Web(tmp_path)
    yield w
    w.close()


@pytest.fixture
def ro(tmp_path):
    w = Web(tmp_path, control=False)
    yield w
    w.close()


def seed(tmp_path):
    runs = tmp_path / "runs"
    write_summary_run(runs, "20261225-090000", steps=LOOP, total=0.5, logs=[("triage", "work", 0.1)], request="<b>메모 앱</b> 만들어줘")
    write_run(tmp_path, "20261225-100000")  # 게이트 대기(pendingGate 있음)


class TestDashboard:
    def test_dashboard_lists_runs_stats_and_escapes_text(self, web, tmp_path):
        seed(tmp_path)
        code, headers, html = web.request("GET", "/")
        assert code == 200 and headers["Content-Type"].startswith("text/html")
        assert "20261225-090000" in html and "$0.5000" in html and "completed" in html
        assert "&lt;b&gt;메모 앱" in html and "<b>메모 앱</b>" not in html  # 요청 글은 이스케이프된다
        assert "누적 비용" in html and "새 요청" in html and "응답을 기다리는 게이트" in html and "schema_signoff" in html

    def test_security_headers(self, web):
        _, headers, _ = web.request("GET", "/")
        csp = headers["Content-Security-Policy"]
        assert "default-src 'none'" in csp and "script-src 'self'" in csp  # 인라인 스크립트는 막고 같은 출처 파일만 허용(D55)
        assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
        assert headers["X-Frame-Options"] == "DENY" and headers["X-Content-Type-Options"] == "nosniff"

    def test_read_only_mode_hides_forms(self, ro, tmp_path):
        seed(tmp_path)
        _, _, html = ro.request("GET", "/")
        assert "<form" not in html and "--control" in html and "token" not in html

    def test_run_page_shows_steps_and_gate_form(self, web, tmp_path):
        seed(tmp_path)
        code, _, html = web.request("GET", "/runs/20261225-100000")
        assert code == 200 and "schema_signoff" in html and 'action="/ui/runs/20261225-100000/gate"' in html and TOKEN in html
        code, _, html = web.request("GET", "/runs/20261225-090000")
        assert "triage" in html and "review" in html and "<form" not in html  # 완료한 실행엔 폼이 없다

    def test_unknown_run_page_is_404(self, web):
        assert web.request("GET", "/runs/nope")[0] == 404
        assert web.request("GET", "/runs/..%2f..%2fetc")[0] in (400, 404)
        assert web.request("GET", "/nothing")[0] == 404

    def test_run_without_meta_shows_startup_log(self, web, tmp_path):
        d = tmp_path / "runs" / "boot"
        d.mkdir(parents=True)
        (d / "progress.log").write_text("실행하지 못했습니다: 작업 폴더가 겹칩니다 <x>", encoding="utf-8")
        code, _, html = web.request("GET", "/runs/boot")
        assert code == 200 and "작업 폴더가 겹칩니다 &lt;x&gt;" in html

    def test_running_run_refreshes_and_hides_actions(self, web, tmp_path):
        seed(tmp_path)
        web.jobs._procs["20261225-100000"] = type("P", (), {"poll": lambda self: None})()
        _, _, html = web.request("GET", "/runs/20261225-100000")
        assert 'http-equiv="refresh"' in html and "running" in html and "gate\"" not in html

    def test_progress_endpoint_returns_tail(self, web, tmp_path):
        seed(tmp_path)
        (tmp_path / "runs" / "20261225-090000" / "progress.log").write_text("\n".join(f"줄{i}" for i in range(100)), encoding="utf-8")
        code, _, body = web.request("GET", "/api/runs/20261225-090000/progress?lines=3")
        assert code == 200 and json.loads(body)["lines"] == ["줄97", "줄98", "줄99"]


class TestPostSecurity:
    def test_post_without_token_is_forbidden_and_starts_nothing(self, web):
        assert web.form("/ui/run", {"request": "x"}, token=None)[0] == 403
        assert web.form("/ui/run", {"request": "x"}, token="wrong")[0] == 403
        assert web.launcher.calls == []

    def test_foreign_origin_is_forbidden(self, web):
        assert web.form("/ui/run", {"request": "x"}, headers={"Origin": "http://evil.example"})[0] == 403
        assert web.launcher.calls == []

    def test_same_origin_is_accepted(self, web):
        code, _, _ = web.form("/ui/run", {"request": "x"}, headers={"Origin": f"http://127.0.0.1:{web.port}"})
        assert code == 303 and len(web.launcher.calls) == 1

    def test_foreign_host_header_is_forbidden(self, web):
        assert web.form("/ui/run", {"request": "x"}, headers={"Host": "evil.example"})[0] == 403

    def test_control_disabled_rejects_posts(self, ro):
        assert ro.form("/ui/run", {"request": "x"})[0] == 403

    def test_oversized_body_is_rejected(self, web):
        assert web.request("POST", "/ui/run", "request=" + "x" * 70000)[0] == 413

    def test_unknown_post_path_is_404(self, web):
        assert web.form("/ui/nothing", {})[0] == 404


class TestControl:
    def test_start_run_redirects_to_its_page(self, web):
        code, headers, _ = web.form("/ui/run", {"request": "메모 앱을 만들어줘"})
        run_id = web.launcher.calls[0][1].name
        assert code == 303 and headers["Location"] == f"/runs/{run_id}"

    def test_bad_request_redirects_back_with_message(self, web):
        code, headers, _ = web.form("/ui/run", {"request": "   "})
        assert code == 303 and headers["Location"].startswith("/?msg=") and web.launcher.calls == []

    def test_second_start_while_running_waits_in_the_queue(self, web):
        web.form("/ui/run", {"request": "첫째"})
        code, headers, _ = web.form("/ui/run", {"request": "둘째"})
        assert code == 303 and headers["Location"].startswith("/runs/") and len(web.launcher.calls) == 1
        _, _, html = web.request("GET", "/")
        assert "대기열" in html and "둘째" in html and "취소" in html  # 대시보드에 대기열과 취소 버튼이 보인다
        queued_id = headers["Location"].rsplit("/", 1)[1]
        _, _, page = web.request("GET", f"/runs/{queued_id}")
        assert "대기" in page and "1번째" in page

    def test_gate_answer_resumes(self, web, tmp_path):
        write_run(tmp_path, "r1")
        code, headers, _ = web.form("/ui/runs/r1/gate", {"answer": "approved"})
        assert code == 303 and headers["Location"] == "/runs/r1"
        cmd = web.launcher.calls[0][0]
        assert cmd[cmd.index("--gate-answer") + 1] == "schema_signoff=approved"

    def test_resume_button(self, web, tmp_path):
        write_run(tmp_path, "r1", status="agent-timeout", pending=False)
        assert web.form("/ui/runs/r1/resume", {})[0] == 303 and len(web.launcher.calls) == 1

    def test_message_is_escaped_in_the_page(self, web):
        _, _, html = web.request("GET", "/?msg=" + "%3Cscript%3Ealert(1)%3C/script%3E")
        assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


class TestJsonApiControl:
    def j(self, web, method, path, body, token=TOKEN):
        headers = {"X-Sglab-Token": token} if token else {}
        return web.request(method, path, json.dumps(body), headers, ctype="application/json")

    def test_post_runs_creates_and_returns_id(self, web):
        code, _, body = self.j(web, "POST", "/api/runs", {"request": "요청"})
        assert code == 201 and json.loads(body)["id"] == web.launcher.calls[0][1].name

    def test_requires_token_header(self, web):
        assert self.j(web, "POST", "/api/runs", {"request": "요청"}, token=None)[0] == 403

    def test_bad_json_is_400(self, web):
        code, _, _ = web.request("POST", "/api/runs", "{not json", {"X-Sglab-Token": TOKEN}, ctype="application/json")
        assert code == 400

    def test_second_request_is_queued_and_queue_endpoint_lists_it(self, web):
        self.j(web, "POST", "/api/runs", {"request": "첫째"})
        code, _, body = self.j(web, "POST", "/api/runs", {"request": "둘째"})
        assert code == 201 and json.loads(body)["queued"] is True
        code, _, body = web.request("GET", "/api/queue")
        assert code == 200 and [q["kind"] for q in json.loads(body)] == ["start"]

    def test_cancel_endpoint(self, web):
        self.j(web, "POST", "/api/runs", {"request": "첫째"})
        queued = json.loads(self.j(web, "POST", "/api/runs", {"request": "둘째"})[2])["id"]
        assert self.j(web, "POST", f"/api/runs/{queued}/cancel", {})[0] == 202
        assert json.loads(web.request("GET", "/api/queue")[2]) == []
        assert self.j(web, "POST", f"/api/runs/{queued}/cancel", {})[0] == 400

    def test_queue_full_is_409(self, web):
        for i in range(21):
            assert self.j(web, "POST", "/api/runs", {"request": f"요청 {i}"})[0] == 201
        assert self.j(web, "POST", "/api/runs", {"request": "넘침"})[0] == 409

    def test_gate_and_resume_endpoints(self, web, tmp_path):
        write_run(tmp_path, "r1")
        assert self.j(web, "POST", "/api/runs/r1/gate", {"answer": "approved"})[0] == 202
        web.launcher.procs[0].code = 0
        write_run(tmp_path, "r2", status="agent-error", pending=False)
        assert self.j(web, "POST", "/api/runs/r2/resume", {})[0] == 202
        assert self.j(web, "POST", "/api/runs/nope/gate", {"answer": "a"})[0] == 400

    def test_token_is_not_exposed_by_get_api(self, web, tmp_path):
        seed(tmp_path)
        for path in ("/api/runs", "/api/runs/20261225-090000", "/api/gates", "/api/releases", "/api/health"):
            assert TOKEN not in web.request("GET", path)[2]


class TestServeCli:
    def test_control_requires_loopback_and_valid_workdir(self, tmp_path, capsys):
        assert main(["serve", "--control", "--host", "0.0.0.0", "--log-dir", str(tmp_path)]) == 2
        assert main(["serve", "--control", "--factory", str(tmp_path / "no-factory"), "--log-dir", str(tmp_path)]) == 2
        assert main(["serve", "--control", "--factory", str(FACTORY), "--workdir", str(FACTORY), "--log-dir", str(tmp_path)]) == 2


class TestEncoding:
    def test_invalid_utf8_body_is_rejected_not_replaced(self, web):
        # 셸 코드페이지로 깨진 바이트가 에이전트 요청으로 들어가면 안 된다.
        code, _, body = web.request("POST", "/api/runs", "{\"request\": \"메모\"}".encode("cp949"), {"X-Sglab-Token": TOKEN}, ctype="application/json")
        assert code == 400 and "UTF-8" in body and web.launcher.calls == []

    def test_percent_encoded_non_utf8_form_is_rejected(self, web):
        # curl 등이 셸 코드페이지(cp949)로 퍼센트 인코딩해 보내면 기존에는 U+FFFD 로 바뀌어 에이전트 요청이 깨졌다.
        from urllib.parse import quote
        body = ("token=" + TOKEN + "&request=" + quote("블로그 만들어줘", encoding="cp949")).encode("ascii")
        code, _, text = web.request("POST", "/ui/run", body, {}, ctype="application/x-www-form-urlencoded")
        assert code == 400 and "UTF-8" in text and web.launcher.calls == []


class TestGateAge:
    def test_pending_gate_shows_since_when(self, web, tmp_path):
        seed(tmp_path)
        _, _, body = web.request("GET", "/api/gates")
        gate = json.loads(body)[0]
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", gate["waitingSince"])
        _, _, html = web.request("GET", "/")
        assert "대기 시작" in html and gate["waitingSince"][:10] in html


class TestKeyboard:
    """E5 / D55: 키보드 단축키와 포커스. 작은 JS 는 별도 파일로만 제공한다."""

    def test_script_is_served_and_linked(self, web):
        code, headers, js = web.request("GET", "/static/keys.js")
        assert code == 200 and headers["Content-Type"].startswith("application/javascript")
        _, _, home = web.request("GET", "/")
        assert '<script src="/static/keys.js" defer></script>' in home
        assert "<script>" not in home  # 인라인 스크립트 없음

    def test_script_has_no_network_or_eval(self, web):
        _, _, js = web.request("GET", "/static/keys.js")
        for bad in ("fetch(", "XMLHttpRequest", "eval(", "innerHTML", "document.write"):
            assert bad not in js

    def test_unknown_static_is_404(self, web):
        assert web.request("GET", "/static/other.js")[0] == 404

    def test_gate_markup_has_key_hooks(self, web, tmp_path):
        seed(tmp_path)
        _, _, html = web.request("GET", "/runs/20261225-100000")
        assert 'data-key="approve"' in html and 'data-key="feedback"' in html
        _, _, home = web.request("GET", "/")
        assert 'data-key="request"' in home

    def test_focus_visible_style_and_help_hint(self, web):
        _, _, home = web.request("GET", "/")
        assert ":focus-visible" in home and "?" in home and "단축키" in home


class TestDecisionsShown:
    """N7: 에이전트가 혼자 정한 해석은 게이트 화면과 API 에 강조해서 보인다."""

    def test_gate_panel_and_api_list_the_decisions(self, web, tmp_path):
        from test_jobs import write_run as wr
        wr(tmp_path, "20261226-090000", decisions=["'항상 JSON' 과 '텍스트 유지' 가 충돌해 <b>--format</b> 으로 풀었다"])
        _, _, html = web.request("GET", "/runs/20261226-090000")
        assert "사람이 확인할 해석" in html and "&lt;b&gt;--format&lt;/b&gt;" in html and "<b>--format</b>" not in html
        _, _, home = web.request("GET", "/")
        assert "사람이 확인할 해석" in home
        import json
        _, _, body = web.request("GET", "/api/gates")
        item = next(g for g in json.loads(body) if g["runId"] == "20261226-090000")
        assert item["decisions"] == ["'항상 JSON' 과 '텍스트 유지' 가 충돌해 <b>--format</b> 으로 풀었다"]

    def test_no_decisions_no_warning_block(self, web, tmp_path):
        seed(tmp_path)
        _, _, html = web.request("GET", "/runs/20261225-100000")
        assert "사람이 확인할 해석" not in html


class TestBlockedGateForm:
    """P1/D58: 에이전트가 막혔다고 보고한 게이트는 '그대로 다시 시도·지시·중단' 으로 보인다."""

    def test_blocked_gate_has_retry_instruction_and_abort_buttons(self, web, tmp_path):
        from test_jobs import write_run as wr
        d = wr(tmp_path, "20261226-100000")
        data = json.loads((d / "run.json").read_text(encoding="utf-8"))
        data["pendingGate"] = {"gate": "blocked", "stage": "implement", "prompt": "막힘 사유: foo 설치 불가", "outputs": "'approved'(그대로 다시 시도), 'abort'(중단), 또는 지시"}
        (d / "run.json").write_text(json.dumps(data), encoding="utf-8")
        _, _, html = web.request("GET", "/runs/20261226-100000")
        assert "↻ 그대로 다시 시도" in html and "지시 보내고 다시 시도" in html and "중단하기" in html and 'value="abort"' in html
        assert "foo 설치 불가" in html and "✓ 승인" not in html
