"""CLI 결과물 미리보기(D63): 사람이 인자·표준입력을 넣어 한 번 실행해 보고 출력·종료 코드를 본다."""

from __future__ import annotations

import http.client
import json
import sys
import threading
from urllib.parse import urlencode

import pytest
from test_jobs import Launcher, cfg

from sglab.jobs import JobManager
from sglab.preview import PreviewError, PreviewManager
from sglab.server import make_server

TOKEN = "tok-cli"
SCRIPT = '''import argparse, sys, time
p = argparse.ArgumentParser(description="단어 세기")
p.add_argument("--upper", action="store_true")
p.add_argument("--fail", action="store_true")
p.add_argument("--sleep", type=float, default=0)
p.add_argument("--big", action="store_true")
p.add_argument("words", nargs="*")
a = p.parse_args()
if a.sleep:
    time.sleep(a.sleep)
if a.fail:
    print("오류 났음", file=sys.stderr)
    sys.exit(3)
if a.big:
    print("x" * 100000)
text = " ".join(a.words) or sys.stdin.read()
print(text.upper() if a.upper else text)
'''


def python_cmd(script, args):  # uv 없이 시험한다
    return [sys.executable, script.name, *args]


def ws_with_cli(tmp_path, name="tool.py", text=SCRIPT):
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    (ws / name).write_text(text, encoding="utf-8")
    return ws


def mgr(tmp_path, **kw):
    return PreviewManager(ws_with_cli(tmp_path), 4000, cli_command=python_cmd, probe=lambda p: False, **kw)


class TestStatus:
    def test_single_entry_script_is_a_cli(self, tmp_path):
        s = mgr(tmp_path).status()
        assert s["state"] == "cli" and s["kind"] == "cli" and s["script"] == "tool.py" and not s["canStart"]

    def test_flask_app_keeps_its_server_preview(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "app.py").write_text("def create_app():\n    pass\n", encoding="utf-8")
        s = PreviewManager(ws, 4000, probe=lambda p: False).status()
        assert s["state"] == "stopped" and s["kind"] == "flask"

    def test_nothing_runnable_is_unsupported(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "notes.py").write_text("x = 1\n", encoding="utf-8")
        assert PreviewManager(ws, 4000, probe=lambda p: False).status()["state"] == "unsupported"

    def test_two_entry_scripts_are_ambiguous(self, tmp_path):
        ws = ws_with_cli(tmp_path)
        (ws / "other.py").write_text(SCRIPT, encoding="utf-8")
        assert PreviewManager(ws, 4000, probe=lambda p: False).status()["state"] == "unsupported"

    def test_cli_cannot_be_started_as_a_server(self, tmp_path):
        with pytest.raises(PreviewError):
            mgr(tmp_path).start()


class TestRunCli:
    def test_runs_with_args_and_returns_stdout_and_exit_code(self, tmp_path):
        r = mgr(tmp_path).run_cli("--upper hello world")
        assert r["exitCode"] == 0 and r["stdout"].strip() == "HELLO WORLD" and not r["timedOut"] and "tool.py --upper hello world" in r["command"]

    def test_stdin_is_passed(self, tmp_path):
        assert mgr(tmp_path).run_cli("--upper", "a b\n")["stdout"].strip() == "A B"

    def test_quotes_group_one_argument_and_no_shell_is_used(self, tmp_path):
        r = mgr(tmp_path).run_cli('"hello world" ; echo pwned && dir')
        assert r["stdout"].strip() == "hello world ; echo pwned && dir"  # ; && 는 그냥 인자 글자다

    def test_nonzero_exit_and_stderr(self, tmp_path):
        r = mgr(tmp_path).run_cli("--fail")
        assert r["exitCode"] == 3 and "오류 났음" in r["stderr"]

    def test_help_works(self, tmp_path):
        assert "단어 세기" in mgr(tmp_path).run_cli("--help")["stdout"]

    def test_timeout_kills_the_process(self, tmp_path):
        m = PreviewManager(ws_with_cli(tmp_path), 4000, cli_command=python_cmd, cli_timeout=1.0)
        r = m.run_cli("--sleep 30")
        assert r["timedOut"] and r["exitCode"] is None

    def test_output_is_truncated(self, tmp_path):
        r = mgr(tmp_path).run_cli("--big")
        assert r["truncated"] and len(r["stdout"]) <= 20_100

    def test_runs_in_the_workdir(self, tmp_path):
        ws = ws_with_cli(tmp_path, text="import os\nif __name__ == \"__main__\":\n    print(os.getcwd())\n")
        r = PreviewManager(ws, 4000, cli_command=python_cmd).run_cli("")
        assert r["stdout"].strip() == str(ws.resolve())

    @pytest.mark.parametrize("bad", ['"unclosed', "x" * 2001])
    def test_bad_arguments_are_rejected(self, tmp_path, bad):
        with pytest.raises(PreviewError):
            mgr(tmp_path).run_cli(bad)

    def test_too_long_stdin_is_rejected(self, tmp_path):
        with pytest.raises(PreviewError):
            mgr(tmp_path).run_cli("", "x" * 20_001)

    def test_not_a_cli_is_rejected(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        with pytest.raises(PreviewError):
            PreviewManager(ws, 4000).run_cli("")

    def test_only_one_run_at_a_time(self, tmp_path):
        m = PreviewManager(ws_with_cli(tmp_path), 4000, cli_command=python_cmd)
        out = []
        t = threading.Thread(target=lambda: out.append(m.run_cli("--sleep 2")))
        t.start()
        import time
        time.sleep(0.6)
        with pytest.raises(PreviewError, match="이미 실행"):
            m.run_cli("")
        t.join()
        assert out[0]["exitCode"] == 0


class Web:
    def __init__(self, tmp_path, control=True):
        self.preview = mgr(tmp_path)
        jobs = JobManager(cfg(tmp_path), Launcher()) if control else None
        self.server = make_server(tmp_path / "runs", "127.0.0.1", 0, jobs=jobs, token=TOKEN, preview=self.preview)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def req(self, method, path, fields=None, token=TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        body = urlencode({"token": token, **(fields or {})}) if method == "POST" else None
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


@pytest.fixture
def ro(tmp_path):
    w = Web(tmp_path, control=False)
    yield w
    w.close()


class TestWeb:
    def test_api_status_has_kind_cli(self, web):
        assert json.loads(web.req("GET", "/api/preview")[2])["kind"] == "cli"

    def test_api_run_returns_the_result(self, web):
        code, _, body = web.req("POST", "/api/preview/run", {"args": "--upper abc"})
        assert code == 200 and json.loads(body)["stdout"].strip() == "ABC"

    def test_run_needs_the_token_and_a_control_server(self, web, ro):
        assert web.req("POST", "/api/preview/run", {"args": "x"}, token="wrong")[0] == 403
        assert ro.req("POST", "/api/preview/run", {"args": "x"})[0] == 403

    def test_bad_arguments_are_a_400(self, web):
        assert web.req("POST", "/api/preview/run", {"args": '"open'})[0] == 400

    def test_ui_run_shows_an_escaped_result_page(self, web):
        code, headers, html = web.req("POST", "/ui/preview/run", {"args": "<b>x</b>", "stdin": ""})
        assert code == 200 and headers["Content-Type"].startswith("text/html")
        assert "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html and "종료 코드" in html

    def test_dashboard_shows_a_run_form_for_a_cli(self, web):
        _, _, html = web.req("GET", "/")
        assert "명령줄 도구" in html and 'action="/ui/preview/run"' in html and "tool.py" in html

    def test_read_only_dashboard_has_no_form(self, ro):
        _, _, html = ro.req("GET", "/")
        assert "명령줄 도구" in html and "/ui/preview/run" not in html
