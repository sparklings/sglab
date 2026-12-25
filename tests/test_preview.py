"""결과물 미리보기(포트 4000)와 대시보드 바로가기. docs/decisions.md D44. 실제 서버는 띄우지 않는다(가짜 실행기·탐지기)."""

from __future__ import annotations

import http.client
import json
import threading
from urllib.parse import urlencode

import pytest
from test_jobs import Launcher, cfg

from sglab.cli import build_parser
from sglab.jobs import JobManager
from sglab.preview import PreviewError, PreviewManager
from sglab.server import make_server

TOKEN = "tok-123"


class FakeProc:
    def __init__(self):
        self.code: int | None = None

    def poll(self):
        return self.code


class Fake:
    """실행기·종료기·포트 탐지기를 한데 모은 가짜. `open` 은 포트가 열려 있는지."""

    def __init__(self):
        self.started: list[tuple[list[str], str]] = []
        self.killed: list[FakeProc] = []
        self.procs: list[FakeProc] = []
        self.open = False

    def launch(self, cmd, cwd, log_path):
        self.started.append((cmd, str(cwd)))
        self.procs.append(FakeProc())
        return self.procs[-1]

    def kill(self, proc):
        self.killed.append(proc)
        proc.code = 1
        self.open = False

    def probe(self, port):
        return self.open


def make_ws(tmp_path, create_app=True):
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    (ws / "app.py").write_text("def create_app():\n    pass\n" if create_app else "print('hi')\n", encoding="utf-8")
    return ws


def manager(tmp_path, fake, **kw):
    ws = make_ws(tmp_path, kw.pop("create_app", True))
    return PreviewManager(ws, 4000, launcher=fake.launch, killer=fake.kill, probe=fake.probe, log_path=tmp_path / "preview.log")


class TestManager:
    def test_default_port_and_loopback_command(self, tmp_path):
        fake = Fake()
        m = manager(tmp_path, fake)
        assert m.status()["state"] == "stopped" and m.status()["port"] == 4000
        m.start()
        cmd, cwd = fake.started[0]
        assert cmd[-4:] == ["--host", "127.0.0.1", "--port", "4000"] and "flask" in cmd
        assert cwd == str(tmp_path / "ws")

    def test_state_goes_starting_then_running(self, tmp_path):
        fake = Fake()
        m = manager(tmp_path, fake)
        m.start()
        assert m.status()["state"] == "starting"
        fake.open = True
        s = m.status()
        assert s["state"] == "running" and s["url"] == "http://127.0.0.1:4000/"

    def test_start_twice_does_not_launch_again(self, tmp_path):
        fake = Fake()
        m = manager(tmp_path, fake)
        m.start()
        m.start()
        assert len(fake.started) == 1

    def test_stop_kills_the_process_it_started(self, tmp_path):
        fake = Fake()
        m = manager(tmp_path, fake)
        m.start()
        fake.open = True
        m.stop()
        assert fake.killed == fake.procs and m.status()["state"] == "stopped"

    def test_port_used_by_someone_else_is_refused_and_never_killed(self, tmp_path):
        fake = Fake()
        fake.open = True
        m = manager(tmp_path, fake)
        assert m.status()["state"] == "external"
        with pytest.raises(PreviewError, match="4000"):
            m.start()
        with pytest.raises(PreviewError):
            m.stop()
        assert not fake.started and not fake.killed

    def test_unsupported_workdir(self, tmp_path):
        m = manager(tmp_path, Fake(), create_app=False)
        assert m.status()["state"] == "unsupported"
        with pytest.raises(PreviewError):
            m.start()

    def test_missing_workdir_is_unsupported(self, tmp_path):
        fake = Fake()
        m = PreviewManager(tmp_path / "none", 4000, launcher=fake.launch, killer=fake.kill, probe=fake.probe)
        assert m.status()["state"] == "unsupported"

    def test_exited_process_is_failed_and_can_restart(self, tmp_path):
        fake = Fake()
        m = manager(tmp_path, fake)
        m.start()
        fake.procs[0].code = 3
        assert m.status()["state"] == "failed"
        m.start()
        assert len(fake.started) == 2

    def test_close_stops_it(self, tmp_path):
        fake = Fake()
        m = manager(tmp_path, fake)
        m.start()
        m.close()
        assert fake.killed

    def test_launch_failure_becomes_preview_error(self, tmp_path):
        fake = Fake()

        def boom(cmd, cwd, log_path):
            raise OSError("no uv")

        m = PreviewManager(make_ws(tmp_path), 4000, launcher=boom, killer=fake.kill, probe=fake.probe)
        with pytest.raises(PreviewError, match="no uv"):
            m.start()


class Web:
    def __init__(self, tmp_path, control=True):
        self.fake = Fake()
        self.preview = manager(tmp_path, self.fake)
        jobs = JobManager(cfg(tmp_path), Launcher()) if control else None
        self.server = make_server(tmp_path / "runs", "127.0.0.1", 0, jobs=jobs, token=TOKEN, preview=self.preview)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def req(self, method, path, fields=None, token=TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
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


class TestApiAndPage:
    def test_status_api(self, web):
        code, _, body = web.req("GET", "/api/preview")
        assert code == 200 and json.loads(body)["state"] == "stopped"

    def test_start_and_stop_through_the_api(self, web):
        assert web.req("POST", "/api/preview/start")[0] == 202
        assert len(web.fake.started) == 1
        web.fake.open = True
        assert json.loads(web.req("GET", "/api/preview")[2])["state"] == "running"
        assert web.req("POST", "/api/preview/stop")[0] == 202
        assert web.fake.killed

    def test_post_needs_token(self, web):
        assert web.req("POST", "/api/preview/start", token="wrong")[0] == 403
        assert not web.fake.started

    def test_read_only_server_never_starts_it(self, ro):
        assert ro.req("POST", "/api/preview/start")[0] == 403
        assert not ro.fake.started

    def test_ui_start_redirects_and_unsupported_shows_message(self, tmp_path):
        w = Web(tmp_path)
        try:
            (tmp_path / "ws" / "app.py").write_text("x = 1\n", encoding="utf-8")
            code, headers, _ = w.req("POST", "/ui/preview/start")
            assert code == 303 and "msg=" in headers["Location"]
            assert not w.fake.started
        finally:
            w.close()

    def test_dashboard_shows_start_button_when_stopped(self, web):
        html = web.req("GET", "/")[2]
        assert "4000" in html and 'action="/ui/preview/start"' in html and 'target="_blank"' not in html

    def test_dashboard_shortcut_opens_new_window_when_running(self, web):
        web.req("POST", "/api/preview/start")
        web.fake.open = True
        html = web.req("GET", "/")[2]
        assert 'href="http://127.0.0.1:4000/"' in html and 'target="_blank"' in html and 'rel="noopener' in html
        assert 'action="/ui/preview/stop"' in html

    def test_read_only_dashboard_shows_link_without_buttons(self, ro):
        ro.fake.open = True
        html = ro.req("GET", "/")[2]
        assert 'href="http://127.0.0.1:4000/"' in html and "/ui/preview/" not in html

    def test_starting_state_refreshes_the_page(self, web):
        web.req("POST", "/api/preview/start")
        assert 'http-equiv="refresh"' in web.req("GET", "/")[2]


class TestDefaults:
    def test_serve_defaults_to_3944_and_preview_4000(self):
        a = build_parser().parse_args(["serve"])
        assert a.port == 3944 and a.preview_port == 4000
