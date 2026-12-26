"""설치된 코딩 에이전트 감지와 연결 시험(E3, D52). 외부 네트워크·실제 claude 는 쓰지 않는다(로컬 가짜 서버·가짜 명령).

대상: sglab.connectivity (detect_agents, check_connection, openai_base).
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from sglab.connectivity import detect_agents, openai_base, check_connection
from sglab.settings import Profile

MODELS = {"object": "list", "data": [
    {"id": "auto", "available": True}, {"id": "glm-5", "available": True}, {"id": "gone", "available": False, "unavailable_reason": "x"}]}
USAGE = {"object": "usage", "month": "2026-12", "resetsAt": "2027-01-01T00:00:00.000Z", "requests": 10, "tokens": 1234,
         "requestCap": None, "tokenCap": None, "byPlatform": [{"platform": "nvidia", "requests": 9, "tokens": 1000}]}


@pytest.fixture
def server():
    state = {"seen": [], "usage": USAGE, "models_status": 200}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            state["seen"].append((self.path, self.headers.get("Authorization")))
            if self.path == "/v1/models":
                code, body = state["models_status"], MODELS if state["models_status"] == 200 else {"error": "no"}
            elif self.path == "/v1/usage" and state["usage"] is not None:
                code, body = 200, state["usage"]
            else:
                code, body = 404, {"error": "none"}
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{srv.server_address[1]}"
    yield state
    srv.shutdown()
    srv.server_close()


def profile(url, **kw):
    return Profile(name="p", base_url=url + "/v1", api_key_env="K", **kw)


class TestConnection:
    def test_lists_models_and_usage_with_bearer_key(self, server):
        r = check_connection(profile(server["url"]), {"K": "secret-key-123"})
        assert r["ok"] is True and r["models"]["total"] == 3 and r["models"]["available"] == 2
        assert r["models"]["sample"] == ["auto", "glm-5"]
        assert r["usage"]["requests"] == 10 and r["usage"]["tokens"] == 1234 and r["usage"]["byPlatform"][0]["platform"] == "nvidia"
        assert ("/v1/models", "Bearer secret-key-123") in server["seen"]
        assert "secret-key-123" not in json.dumps(r, ensure_ascii=False)  # 결과에 키가 새지 않는다

    def test_caps_missing_means_remaining_unknown(self, server):
        r = check_connection(profile(server["url"]), {"K": "k"})
        assert r["usage"]["remaining"] is None and "알 수 없" in r["usage"]["note"]

    def test_caps_present_gives_remaining(self, server):
        server["usage"] = {**USAGE, "tokenCap": 2000, "requestCap": 100}
        r = check_connection(profile(server["url"]), {"K": "k"})
        assert r["usage"]["remaining"] == {"tokens": 766, "requests": 90}

    def test_usage_endpoint_absent_is_not_a_failure(self, server):
        server["usage"] = None
        r = check_connection(profile(server["url"]), {"K": "k"})
        assert r["ok"] is True and r["usage"] is None

    def test_auth_failure_is_reported(self, server):
        server["models_status"] = 401
        r = check_connection(profile(server["url"]), {"K": "k"})
        assert r["ok"] is False and "401" in r["message"]

    def test_unreachable_is_reported(self):
        r = check_connection(Profile(name="p", base_url="http://127.0.0.1:1/v1", api_key_env="K"), {"K": "k"}, timeout=2)
        assert r["ok"] is False and "연결" in r["message"]

    def test_missing_key_env_is_reported_without_calling(self, server):
        r = check_connection(profile(server["url"]), {})
        assert r["ok"] is False and "K" in r["message"] and server["seen"] == []

    def test_openai_base(self):
        assert openai_base("http://h:1") == "http://h:1/v1" and openai_base("http://h:1/v1/") == "http://h:1/v1"


class TestDetect:
    def test_finds_commands_and_versions_and_marks_supported(self, tmp_path):
        fake = tmp_path / "fakeagent.py"
        fake.write_text("print('fakeagent 9.9.9')\n", encoding="utf-8")
        found = detect_agents({"claude": (sys.executable, str(fake)), "opencode": ("no-such-command-xyz",)})
        by = {a["name"]: a for a in found}
        assert by["claude"]["installed"] and by["claude"]["version"] == "fakeagent 9.9.9" and by["claude"]["supported"] is True
        assert by["opencode"]["installed"] is False and by["opencode"]["version"] is None and by["opencode"]["supported"] is False

    def test_a_hanging_version_command_times_out(self, tmp_path):
        slow = tmp_path / "slow.py"
        slow.write_text("import time; time.sleep(20)\n", encoding="utf-8")
        (a,) = detect_agents({"gemini": (sys.executable, str(slow))}, timeout=1)
        assert a["installed"] is True and a["version"] is None
