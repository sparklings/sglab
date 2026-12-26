"""서버를 띄운 점검(D62). 실제 하위 프로세스(파이썬 한 줄 서버)로 띄우기·응답 확인·정리를 시험한다. uv·flask 는 쓰지 않는다."""

from __future__ import annotations

import json
import sys
import textwrap

import pytest

from sglab.server_smoke import http_get, smoke_server
from sglab.verify import Check, run_verify

SERVER = textwrap.dedent('''
    import json, sys
    from http.server import BaseHTTPRequestHandler, HTTPServer
    ROUTES = json.loads(sys.argv[2])
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            code = ROUTES.get(self.path, 404)
            self.send_response(code)
            if code in (301, 302):
                self.send_header("Location", "http://example.invalid/")
            self.end_headers()
            self.wfile.write(b"x")
        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", int(sys.argv[1])), H)
    print("SMOKE-READY " + json.dumps(list(ROUTES)), flush=True)
    srv.serve_forever()
''')


def serve(routes: dict[str, int]):
    return lambda port: [sys.executable, "-c", SERVER, str(port), json.dumps(routes)]


class TestSmoke:
    def test_passes_when_every_route_answers_below_500(self, tmp_path):
        c = smoke_server(tmp_path, command=serve({"/": 200, "/new": 200, "/missing": 404}), startup_timeout=15)
        assert c.name == "서버 점검" and c.ok and "3개 경로" in c.detail and c.blocking

    def test_fails_on_a_500(self, tmp_path):
        c = smoke_server(tmp_path, command=serve({"/": 200, "/boom": 500}), startup_timeout=15)
        assert not c.ok and "/boom" in c.detail and "500" in c.detail

    def test_redirects_are_not_followed(self, tmp_path):
        c = smoke_server(tmp_path, command=serve({"/": 302}), startup_timeout=15)
        assert c.ok  # 외부 주소로 따라가지 않고 3xx 응답 자체를 정상으로 본다

    def test_server_that_exits_at_startup_fails_with_the_log_tail(self, tmp_path):
        c = smoke_server(tmp_path, command=lambda port: [sys.executable, "-c", "raise SystemExit('설정 오류: DATABASE 없음')"], startup_timeout=15)
        assert not c.ok and "시작되지 않았습니다" in c.detail and "설정 오류" in c.detail

    def test_never_ready_times_out_and_the_process_is_killed(self, tmp_path):
        procs = []
        from sglab.preview import launch_preview

        def launcher(cmd, cwd, log):
            p = launch_preview(cmd, cwd, log)
            procs.append(p)
            return p
        c = smoke_server(tmp_path, command=lambda port: [sys.executable, "-c", "import time; time.sleep(60)"], startup_timeout=1.5, launcher=launcher)
        assert not c.ok and "준비되지 않았습니다" in c.detail
        assert procs[0].poll() is not None  # 점검이 끝났으니 프로세스는 남지 않는다

    def test_process_is_killed_after_success_too(self, tmp_path):
        procs = []
        from sglab.preview import launch_preview

        def launcher(cmd, cwd, log):
            procs.append(launch_preview(cmd, cwd, log))
            return procs[-1]
        assert smoke_server(tmp_path, command=serve({"/": 200}), startup_timeout=15, launcher=launcher).ok
        assert procs[0].poll() is not None

    def test_only_loopback_is_used(self, tmp_path):
        seen = []
        c = smoke_server(tmp_path, command=serve({"/": 200}), startup_timeout=15, getter=lambda url, t: seen.append(url) or 200)
        assert c.ok and seen and all(u.startswith("http://127.0.0.1:") for u in seen)

    def test_route_count_is_capped(self, tmp_path):
        seen = []
        routes = {f"/r{i}": 200 for i in range(80)}
        smoke_server(tmp_path, command=serve(routes), startup_timeout=15, getter=lambda url, t: seen.append(url) or 200, max_routes=10)
        assert len(seen) == 10 and seen[0].endswith("/")  # 루트를 먼저 본다

    def test_connection_failure_is_a_failure(self, tmp_path):
        c = smoke_server(tmp_path, command=serve({"/": 200}), startup_timeout=15, getter=lambda url, t: "연결 실패")
        assert not c.ok and "연결 실패" in c.detail


class TestHttpGet:
    def test_returns_status_codes_and_never_raises(self):
        assert http_get("http://127.0.0.1:1/", 0.5) in ("연결 실패",) or isinstance(http_get("http://127.0.0.1:1/", 0.5), str)


class TestRunVerifyIntegration:
    def flask_ws(self, tmp_path):
        (tmp_path / "app.py").write_text("def create_app(db):\n    pass\n", encoding="utf-8")
        return tmp_path

    def runner(self, cmd, cwd, timeout):
        return 0, "1 passed" if "pytest" in cmd else '{"a": 1, "실패": []}'

    def test_server_check_is_added_for_flask_apps(self, tmp_path):
        res = run_verify(self.flask_ws(tmp_path), self.runner, server_check=lambda wd: Check("서버 점검", True, "2개 경로"))
        assert [c.name for c in res.checks] == ["pytest", "점검 도구", "서버 점검"] and res.passed

    def test_failing_server_check_fails_verify(self, tmp_path):
        res = run_verify(self.flask_ws(tmp_path), self.runner, server_check=lambda wd: Check("서버 점검", False, "/ → 500"))
        assert not res.passed and "서버 점검: 실패" in res.summary

    def test_skipped_when_the_probe_tool_failed(self, tmp_path):
        def runner(cmd, cwd, timeout):
            return (1, '{"실패": ["x"]}') if "python" in cmd else (0, "1 passed")
        called = []
        res = run_verify(self.flask_ws(tmp_path), runner, server_check=lambda wd: called.append(1))
        assert not res.passed and not called

    def test_not_run_for_non_flask_deliverables_or_with_a_custom_runner(self, tmp_path):
        called = []
        run_verify(tmp_path, self.runner, server_check=lambda wd: called.append(1))
        assert not called
        b = tmp_path / "b"
        b.mkdir()
        res = run_verify(self.flask_ws(b), self.runner)  # runner 를 바꿔 끼우면 실제 서버를 띄우지 않는다(uv·포트를 쓰지 않는다)
        assert [c.name for c in res.checks] == ["pytest", "점검 도구"]


class TestScenariosOnSmoke:
    """D71: 서버 점검이 같은 서버에서 스펙의 확인 시나리오를 실행하고 결과를 `extra` 로 돌려준다."""

    SCN = [{"name": "목록이 열린다", "steps": [{"do": "GET /", "expect": {"status": 200, "contains": ["x"]}}]}]

    def test_scenarios_run_on_the_same_server(self, tmp_path):
        c = smoke_server(tmp_path, command=serve({"/": 200}), startup_timeout=15, scenarios=self.SCN)
        assert c.ok and [e.name for e in c.extra] == ["확인 시나리오"] and c.extra[0].ok

    def test_failing_scenario_is_a_blocking_failure(self, tmp_path):
        bad = [{"name": "없는 것", "steps": [{"do": "GET /nope-nope", "expect": {"status": 200}}]}]
        # 라우트에 없는 경로는 404 → 시나리오 실패, 서버 점검 자체는 통과
        c = smoke_server(tmp_path, command=serve({"/": 200}), startup_timeout=15, scenarios=bad)
        assert c.ok and not c.extra[0].ok and c.extra[0].blocking and "없는 것" in c.extra[0].detail

    def test_scenarios_are_skipped_when_get_checks_fail(self, tmp_path):
        c = smoke_server(tmp_path, command=serve({"/": 200, "/boom": 500}), startup_timeout=15, scenarios=self.SCN)
        assert not c.ok and c.extra == []

    def test_no_scenarios_means_no_extra(self, tmp_path):
        assert smoke_server(tmp_path, command=serve({"/": 200}), startup_timeout=15).extra == []

    def test_runner_is_injectable_and_gets_the_loopback_base(self, tmp_path):
        seen = []
        smoke_server(tmp_path, command=serve({"/": 200}), startup_timeout=15, scenarios=self.SCN,
                     scenario_runner=lambda base, s: seen.append(base) or [{"name": "n", "ok": True, "failure": ""}])
        assert seen and seen[0].startswith("http://127.0.0.1:")


class TestVerifyScenarioNotes:

    def test_missing_block_is_a_non_blocking_note(self, tmp_path):
        from sglab.verify import _scenario_notes
        (tmp_path / "SPEC.md").write_text("# 스펙", encoding="utf-8")
        found, notes = _scenario_notes(tmp_path, None)
        assert found is None and notes[0].ok and not notes[0].blocking and "요구 대조를 하지 못했다" in notes[0].detail

    def test_bad_block_is_a_blocking_failure(self, tmp_path):
        from sglab.verify import _scenario_notes
        (tmp_path / "SPEC.md").write_text("```sglab-checks\n{깨짐\n```", encoding="utf-8")
        found, notes = _scenario_notes(tmp_path, None)
        assert found is None and not notes[0].ok and notes[0].blocking and "형식 오류" in notes[0].detail

    def test_valid_block(self, tmp_path):
        from sglab.verify import _scenario_notes
        (tmp_path / "SPEC.md").write_text('```sglab-checks\n{"scenarios": [{"name": "a", "steps": [{"do": "GET /", "expect": {"status": 200}}]}]}\n```', encoding="utf-8")
        found, notes = _scenario_notes(tmp_path, None)
        assert found and notes == []
