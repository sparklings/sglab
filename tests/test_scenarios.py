"""확인 시나리오(P8, D71): 스펙의 요구를 sglab 이 실행 중인 서버·CLI 에 직접 시험한다. 진짜 HTTP 서버(표준 라이브러리)와 하위 프로세스를 쓴다."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from sglab import scenarios as sc

BLOCK = "```sglab-checks\n{}\n```"


def spec(obj, pre="# 스펙\n설명\n\n"):
    return pre + BLOCK.format(json.dumps(obj, ensure_ascii=False))


class TestParse:
    def test_extracts_the_block(self):
        got, err = sc.parse_scenarios(spec({"scenarios": [{"name": "a", "steps": [{"do": "GET /", "expect": {"status": 200}}]}]}))
        assert err is None and got[0]["name"] == "a"

    def test_no_block_is_none_without_error(self):
        assert sc.parse_scenarios("# 스펙만 있다") == (None, None)

    def test_bad_json_is_an_error(self):
        got, err = sc.parse_scenarios("```sglab-checks\n{깨진\n```")
        assert got is None and "JSON" in err

    @pytest.mark.parametrize("bad", [
        {"scenarios": "x"}, {"scenarios": [{"name": "n"}]}, {"scenarios": [{"name": "n", "steps": []}]},
        {"scenarios": [{"name": "n", "steps": [{"do": "FETCH /", "expect": {}}]}]},
        {"scenarios": [{"name": "n", "steps": [{"do": "GET http://evil.example/", "expect": {}}]}]},
        {"scenarios": [{"name": "n", "steps": [{"do": "GET //evil.example/", "expect": {}}]}]},
        {"scenarios": [{"name": "n", "steps": [{"do": "GET /", "expect": {"status": "ok"}}]}]},
        {"scenarios": [{"name": "n", "steps": [{"do": "GET /"}]}]},
    ])
    def test_invalid_shapes_are_rejected(self, bad):
        got, err = sc.parse_scenarios(spec(bad))
        assert got is None and err

    def test_caps(self):
        many = {"scenarios": [{"name": f"s{i}", "steps": [{"do": "GET /", "expect": {"status": 200}}]} for i in range(sc.MAX_SCENARIOS + 1)]}
        assert sc.parse_scenarios(spec(many))[0] is None
        long = {"scenarios": [{"name": "s", "steps": [{"do": "GET /", "expect": {"status": 200}}] * (sc.MAX_STEPS + 1)}]}
        assert sc.parse_scenarios(spec(long))[0] is None

    def test_cli_scenarios_are_valid(self):
        got, err = sc.parse_scenarios(spec({"scenarios": [{"name": "c", "cli": {"args": "--n 3", "stdin": "x"}, "expect": {"exit": 0, "contains": ["3"]}}]}))
        assert err is None and got[0]["cli"]["args"] == "--n 3"


class TestFreshness:
    def test_old_spec_is_ignored(self, tmp_path):
        (tmp_path / "SPEC.md").write_text(spec({"scenarios": [{"name": "a", "steps": [{"do": "GET /", "expect": {"status": 200}}]}]}), encoding="utf-8")
        got, note = sc.load(tmp_path, since=time.time() + 100)
        assert got is None and "이전 실행" in note

    def test_new_spec_is_used(self, tmp_path):
        (tmp_path / "SPEC.md").write_text(spec({"scenarios": [{"name": "a", "steps": [{"do": "GET /", "expect": {"status": 200}}]}]}), encoding="utf-8")
        got, note = sc.load(tmp_path, since=time.time() - 100)
        assert got and note == ""

    def test_missing_spec(self, tmp_path):
        assert sc.load(tmp_path, since=0)[0] is None

    def test_without_since_everything_counts(self, tmp_path):
        (tmp_path / "SPEC.md").write_text(spec({"scenarios": [{"name": "a", "steps": [{"do": "GET /", "expect": {"status": 200}}]}]}), encoding="utf-8")
        assert sc.load(tmp_path, since=None)[0]


class App(BaseHTTPRequestHandler):
    posts: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8", headers=None):
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        u = urlsplit(self.path)
        if u.path == "/":
            q = (parse_qs(u.query).get("q") or [""])[0]
            hits = [p for p in App.posts if q in p["title"] or q in p["body"]]
            return self._send(200, "<h1>목록</h1>" + "".join(f"<li>{p['title']}</li>" for p in hits))
        if u.path.startswith("/posts/"):
            i = u.path.rsplit("/", 1)[1]
            p = next((x for x in App.posts if str(x["id"]) == i), None)
            return self._send(200, p["title"], ) if p else self._send(404, "없음")
        if u.path == "/api":
            return self._send(200, json.dumps({"items": [{"sku": "A1", "qty": 3}], "ok": True}), "application/json")
        self._send(404, "없음")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8")
        if self.headers.get("Content-Type", "").startswith("application/json"):
            data = json.loads(raw)
        else:
            data = {k: v[0] for k, v in parse_qs(raw).items()}
        if self.path == "/create":
            if not data.get("title"):
                return self._send(400, "제목이 필요합니다")
            p = {"id": len(App.posts) + 1, **data}
            App.posts.append(p)
            return self._send(303, "", headers={"Location": f"/posts/{p['id']}"})
        self._send(404, "없음")


@pytest.fixture
def base():
    App.posts = []
    s = ThreadingHTTPServer(("127.0.0.1", 0), App)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_address[1]}"
    s.shutdown()


def run(base, scenarios):
    return sc.run_http(base, scenarios)


class TestHttp:
    def test_passing_scenario_with_save_and_substitution(self, base):
        res = run(base, [{"name": "글을 쓰면 상세가 열린다", "steps": [
            {"do": "POST /create", "form": {"title": "사과", "body": "과일"}, "save": {"id": "/posts/(\\d+)"}, "expect": {"status": 303}},
            {"do": "GET /posts/{id}", "expect": {"status": 200, "contains": ["사과"]}},
        ]}])
        assert res[0]["ok"] and res[0]["failure"] == ""

    def test_search_requirement_catches_a_wrong_implementation(self, base):
        # 요구: 본문으로도 검색된다. 이 앱의 검색은 제목·본문 모두 본다 → 통과
        steps = [{"do": "POST /create", "form": {"title": "사과", "body": "과일"}, "expect": {"status": 303}},
                 {"do": "GET /?q=과일", "expect": {"status": 200, "contains": ["사과"]}}]
        assert run(base, [{"name": "본문 검색", "steps": steps}])[0]["ok"]
        # 제목만 보는 잘못된 구현을 흉내 낸다 → 시나리오가 잡는다
        App.posts = []
        orig = App.do_GET

        def title_only(self):
            if self.path.startswith("/?q="):
                q = parse_qs(urlsplit(self.path).query)["q"][0]
                return self._send(200, "".join(f"<li>{p['title']}</li>" for p in App.posts if q in p["title"]))
            return orig(self)
        App.do_GET = title_only
        try:
            bad = run(base, [{"name": "본문 검색", "steps": steps}])[0]
        finally:
            App.do_GET = orig
        assert not bad["ok"] and "사과" in bad["failure"] and "GET /?q=" in bad["failure"]

    def test_status_list_and_wrong_status(self, base):
        ok = run(base, [{"name": "s", "steps": [{"do": "GET /", "expect": {"status": [200, 204]}}]}])[0]
        bad = run(base, [{"name": "s", "steps": [{"do": "GET /nope", "expect": {"status": 200}}]}])[0]
        assert ok["ok"] and not bad["ok"] and "404" in bad["failure"]

    def test_not_contains(self, base):
        r = run(base, [{"name": "s", "steps": [{"do": "POST /create", "form": {"title": "x"}, "expect": {"status": 303}},
                                               {"do": "GET /", "expect": {"status": 200, "not_contains": ["x"]}}]}])[0]
        assert not r["ok"] and "들어 있으면 안" in r["failure"]

    def test_json_body_and_json_subset(self, base):
        r = run(base, [{"name": "api", "steps": [{"do": "GET /api", "expect": {"status": 200, "json": {"ok": True, "items": [{"sku": "A1", "qty": 3}]}}}]}])[0]
        assert r["ok"]
        bad = run(base, [{"name": "api", "steps": [{"do": "GET /api", "expect": {"json": {"ok": False}}}]}])[0]
        assert not bad["ok"] and "ok" in bad["failure"]

    def test_json_request_body(self, base):
        r = run(base, [{"name": "j", "steps": [{"do": "POST /create", "json": {"title": "t"}, "expect": {"status": 303}}]}])[0]
        assert r["ok"]

    def test_validation_error_status(self, base):
        r = run(base, [{"name": "빈 제목은 거절", "steps": [{"do": "POST /create", "form": {"title": ""}, "expect": {"status": 400}}]}])[0]
        assert r["ok"]

    def test_failed_scenario_stops_at_first_failed_step(self, base):
        r = run(base, [{"name": "s", "steps": [{"do": "GET /nope", "expect": {"status": 200}}, {"do": "GET /", "expect": {"status": 200}}]}])[0]
        assert not r["ok"] and r["failedStep"] == 1

    def test_unresolved_variable_fails_clearly(self, base):
        r = run(base, [{"name": "s", "steps": [{"do": "GET /posts/{id}", "expect": {"status": 200}}]}])[0]
        assert not r["ok"] and "{id}" in r["failure"]

    def test_connection_failure_is_a_failed_step(self):
        r = sc.run_http("http://127.0.0.1:1", [{"name": "s", "steps": [{"do": "GET /", "expect": {"status": 200}}]}], timeout=1)[0]
        assert not r["ok"] and "연결" in r["failure"]

    def test_scenarios_do_not_follow_redirects_off_host(self, base):
        r = run(base, [{"name": "리다이렉트는 따라가지 않는다", "steps": [{"do": "POST /create", "form": {"title": "a"}, "expect": {"status": 303}}]}])[0]
        assert r["ok"]


class TestCli:
    def runner(self, rc, out):
        return lambda cmd, cwd, stdin, timeout: (rc, out)

    def test_cli_scenario_checks_exit_and_output(self, tmp_path):
        scn = [{"name": "세 번", "cli": {"args": "--n 3", "stdin": "hi"}, "expect": {"exit": 0, "contains": ["hihihi"]}}]
        seen = {}

        def runner(cmd, cwd, stdin, timeout):
            seen.update(cmd=cmd, stdin=stdin)
            return 0, "hihihi\n"
        r = sc.run_cli(tmp_path / "tool.py", tmp_path, scn, runner=runner)[0]
        assert r["ok"] and seen["cmd"][-2:] == ["--n", "3"] and seen["stdin"] == "hi"

    def test_wrong_exit_code(self, tmp_path):
        scn = [{"name": "에러", "cli": {"args": "--bad"}, "expect": {"exit": 2}}]
        r = sc.run_cli(tmp_path / "t.py", tmp_path, scn, runner=self.runner(0, "ok"))[0]
        assert not r["ok"] and "종료 코드" in r["failure"]

    def test_default_exit_is_zero(self, tmp_path):
        scn = [{"name": "x", "cli": {"args": ""}, "expect": {"contains": ["a"]}}]
        assert not sc.run_cli(tmp_path / "t.py", tmp_path, scn, runner=self.runner(1, "a"))[0]["ok"]

    def test_http_scenarios_are_skipped_for_cli(self, tmp_path):
        scn = [{"name": "h", "steps": [{"do": "GET /", "expect": {"status": 200}}]}]
        assert sc.run_cli(tmp_path / "t.py", tmp_path, scn, runner=self.runner(0, ""))== []


class TestCheck:
    def test_summary_lists_failed_scenarios(self):
        results = [{"name": "a", "ok": True, "failure": ""}, {"name": "b", "ok": False, "failure": "GET /x → 404 (기대 200)"}]
        c = sc.to_check(results)
        assert not c.ok and c.blocking and "b" in c.detail and "1/2" in c.detail

    def test_all_pass(self):
        c = sc.to_check([{"name": "a", "ok": True, "failure": ""}])
        assert c.ok and "1개" in c.detail

    def test_empty_is_none(self):
        assert sc.to_check([]) is None
