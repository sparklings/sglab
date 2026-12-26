"""설정 화면과 API(E3, D52): 키 값 비노출, 변경은 --control + 토큰, 연결 시험.

대상: server 의 `/settings`, `/api/settings`, `/api/agents`, `POST /ui/settings/*`, ui.settings_page.
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote_plus as unquote

import pytest
from test_web import TOKEN, Web  # noqa: F401

from sglab import server as server_mod
from sglab.settings import load, settings_path

SECRET = "super-secret-key-value-999"
AGENTS = [{"name": "claude", "installed": True, "version": "2.1.0", "supported": True},
          {"name": "opencode", "installed": True, "version": "1.0", "supported": True}]


@pytest.fixture(autouse=True)
def no_real_detection(monkeypatch):
    monkeypatch.setattr(server_mod, "detect_agents_cached", lambda: AGENTS)  # 실제 claude --version 을 부르지 않는다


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


FORM = {"name": "freellm", "backend": "claude", "model": "claude-sonnet-4-5", "baseUrl": "http://127.0.0.1:31415/v1",
        "apiKeyEnv": "WEB_TEST_KEY", "costMode": "free"}


def test_read_only_page_lists_profiles_and_agents_without_forms(ro, monkeypatch):
    monkeypatch.setenv("WEB_TEST_KEY", SECRET)
    code, headers, html = ro.request("GET", "/settings")
    assert code == 200 and "default" in html and "opencode" in html and "하나를 골라 씁니다" in html and "gemini" not in html
    assert "/ui/settings/save" not in html and "읽기 전용" in html and SECRET not in html


def test_api_settings_never_contains_key_value(ro, monkeypatch):
    monkeypatch.setenv("WEB_TEST_KEY", SECRET)
    ro_settings = load()
    from sglab.settings import Profile, save, upsert
    upsert(ro_settings, Profile(name="freellm", base_url="http://127.0.0.1:1/v1", api_key_env="WEB_TEST_KEY"))
    save(ro_settings)
    code, _, body = ro.request("GET", "/api/settings")
    data = json.loads(body)
    assert code == 200 and SECRET not in body
    p = next(x for x in data["profiles"] if x["name"] == "freellm")
    assert p["apiKeyEnv"] == "WEB_TEST_KEY" and p["keyEnvSet"] is True and data["backends"] == ["claude", "opencode"]
    assert json.loads(ro.request("GET", "/api/agents")[2])[0]["name"] == "claude"


def test_post_is_refused_without_control_or_token(ro, web):
    assert ro.form("/ui/settings/save", FORM)[0] == 403  # --control 이 꺼져 있다
    assert web.form("/ui/settings/save", FORM, token="틀림")[0] == 403
    assert web.form("/ui/settings/save", FORM, headers={"Origin": "http://evil.example"})[0] == 403
    assert not settings_path().exists()


def test_save_use_and_delete_roundtrip_and_no_secret_in_file(web, monkeypatch):
    monkeypatch.setenv("WEB_TEST_KEY", SECRET)
    code, headers, _ = web.form("/ui/settings/save", FORM)
    assert code == 303 and "msg=" in headers["Location"]
    assert SECRET not in settings_path().read_text(encoding="utf-8")
    assert load().profiles["freellm"].cost_mode == "free"
    assert web.form("/ui/settings/use", {"name": "freellm"})[0] == 303 and load().active == "freellm"
    code, _, html = web.request("GET", "/settings")
    assert "사용 중" in html and "설정됨" in html and SECRET not in html and "/ui/settings/test" in html
    assert web.form("/ui/settings/delete", {"name": "freellm"})[0] == 303 and "freellm" not in load().profiles


def test_invalid_input_is_rejected_with_a_message_and_nothing_saved(web):
    code, headers, _ = web.form("/ui/settings/save", {**FORM, "apiKeyEnv": "freellmapi-0a28키값"})
    assert code == 303 and "환경 변수 이름" in unquote(headers["Location"]) and not settings_path().exists()
    code, headers, _ = web.form("/ui/settings/delete", {"name": "default"})
    assert "기본 프로필" in unquote(headers["Location"])


def test_edit_prefills_the_form(web):
    web.form("/ui/settings/save", FORM)
    _, _, html = web.request("GET", "/settings?edit=freellm")
    assert "프로필 수정" in html and 'value="freellm"' in html and 'value="WEB_TEST_KEY"' in html


class Fake(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        raw = json.dumps({"data": [{"id": "m1", "available": True}]} if self.path == "/v1/models"
                         else {"object": "usage", "month": "2026-12", "requests": 3, "tokens": 30, "byPlatform": []}).encode()
        self.send_response(200 if self.path in ("/v1/models", "/v1/usage") else 404)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


def test_connection_test_shows_models_and_unknown_remaining(web, monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("WEB_TEST_KEY", SECRET)
        web.form("/ui/settings/save", {**FORM, "baseUrl": f"http://127.0.0.1:{srv.server_address[1]}/v1"})
        code, _, html = web.form("/ui/settings/test", {"name": "freellm"})
        assert code == 200 and "연결 시험 결과" in html and "성공" in html and "m1" in html
        assert "잔여량: 알 수 없음" in html and SECRET not in html
        assert re.search(r"요청 3건", html)
    finally:
        srv.shutdown()
        srv.server_close()


def test_connection_test_failure_and_missing_key(web, monkeypatch):
    web.form("/ui/settings/save", {**FORM, "baseUrl": "http://127.0.0.1:1/v1"})
    monkeypatch.delenv("WEB_TEST_KEY", raising=False)
    _, _, html = web.form("/ui/settings/test", {"name": "freellm"})
    assert "실패" in html and "WEB_TEST_KEY" in html
    code, headers, _ = web.form("/ui/settings/test", {"name": "nope"})
    assert code == 303 and "없는 프로필" in unquote(headers["Location"])
