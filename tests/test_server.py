"""`sglab serve` 읽기 전용 상태 API 테스트. docs/decisions.md D38."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest
from test_runs import LOOP, write_run

from sglab.cli import main
from sglab.server import make_server, route


def release_step(version="v0.1"):
    return {"stage": "release", "chosen": "handoff", "run": {"tool": "custom", "data": {"version": version, "commit": "abc", "archive": "a.zip"}}}


@pytest.fixture
def logs(tmp_path):
    write_run(tmp_path, "20261225-090000", steps=LOOP + [release_step()], total=0.5, logs=[("triage", "work", 0.1), ("spec", "gate", None)])
    write_run(tmp_path, "20261225-100000", steps=[("triage", "spec"), ("spec", None)], total=0.1, status="gate-pending",
              extra_run=None, logs=[("triage", "work", 0.1)])
    d = tmp_path / "20261225-100000" / "run.json"
    data = json.loads(d.read_text(encoding="utf-8"))
    data["message"] = "게이트 'schema_signoff'(stage 'spec')에 응답이 없어 멈췄습니다."
    d.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_run(tmp_path, "20261225-110000", logs=[("triage", "work", 0.1)])  # run.json 없음: 중단됨
    return tmp_path


class TestRoute:
    def test_health(self, logs):
        assert route(logs, "/api/health") == (200, {"ok": True})

    def test_runs_list_newest_first_with_limit(self, logs):
        code, body = route(logs, "/api/runs")
        assert code == 200 and [r["id"] for r in body] == ["20261225-110000", "20261225-100000", "20261225-090000"]
        assert [r["id"] for r in route(logs, "/api/runs?limit=1")[1]] == ["20261225-110000"]

    def test_bad_limit_is_400(self, logs):
        assert route(logs, "/api/runs?limit=abc")[0] == 400

    def test_run_detail_has_summary_meta_steps_and_log_names(self, logs):
        code, body = route(logs, "/api/runs/20261225-090000")
        assert code == 200 and body["run"]["status"] == "completed" and body["run"]["release"] == "v0.1"
        assert body["meta"]["request"] == "요청 문장" and body["logs"] == ["01-triage-work.json", "02-spec-gate.json"]
        assert body["steps"][0]["stage"] == "triage"

    def test_incomplete_run_detail_has_no_steps(self, logs):
        code, body = route(logs, "/api/runs/20261225-110000")
        assert code == 200 and body["run"]["status"] == "incomplete" and body["steps"] == []

    def test_log_file(self, logs):
        code, body = route(logs, "/api/runs/20261225-090000/logs/01-triage-work.json")
        assert code == 200 and body["stage"] == "triage"

    @pytest.mark.parametrize("path", ["/api/runs/nope", "/api/runs/20261225-090000/logs/nope.json", "/api/unknown", "/"])
    def test_unknown_is_404(self, logs, path):
        assert route(logs, path)[0] == 404

    @pytest.mark.parametrize("path", ["/api/runs/..", "/api/runs/../x", "/api/runs/20261225-090000/logs/..%2Fmeta.json",
                                      "/api/runs/20261225-090000/logs/../meta.json", "/api/runs/%2e%2e"])
    def test_path_traversal_is_rejected(self, logs, path):
        assert route(logs, path)[0] in (400, 404)

    def test_pending_gates_are_parsed_from_the_stop_message(self, logs):
        code, body = route(logs, "/api/gates")
        assert code == 200 and len(body) == 1 and body[0].pop("waitingSince")  # 대기 시작 시각(run.json 수정 시각)
        assert body == [{"runId": "20261225-100000", "gate": "schema_signoff", "stage": "spec",
                         "resume": "sglab run <팩토리> --resume 20261225-100000 --gate-answer schema_signoff=<응답>"}]

    def test_releases_list(self, logs):
        code, body = route(logs, "/api/releases")
        assert code == 200 and body == [{"version": "v0.1", "runId": "20261225-090000", "commit": "abc", "archive": "a.zip", "state": ""}]  # 작업 폴더를 모르면 상태는 비어 있다(D64)


class TestHttp:
    def _start(self, logs):
        server = make_server(logs, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def test_serves_json_over_http_and_only_get(self, logs):
        server = self._start(logs)
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            with urllib.request.urlopen(base + "/api/runs") as r:
                assert r.status == 200 and r.headers["Content-Type"].startswith("application/json")
                assert len(json.loads(r.read())) == 3
            for method, expected in (("POST", 403), ("PUT", 405), ("DELETE", 405)):  # 실행 제어를 켜지 않으면 POST 도 거절(D40)
                req = urllib.request.Request(base + "/api/runs", method=method, data=b"{}")
                with pytest.raises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(req)
                assert err.value.code == expected
        finally:
            server.shutdown()
            server.server_close()

    def test_foreign_host_header_is_rejected(self, logs):
        server = self._start(logs)
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/api/health", headers={"Host": "evil.example"})
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req)
            assert err.value.code == 403  # DNS 리바인딩으로 로컬 API 를 읽지 못하게
        finally:
            server.shutdown()
            server.server_close()

    def test_non_loopback_bind_is_refused(self, logs):
        with pytest.raises(ValueError):
            make_server(logs, "0.0.0.0", 0)

    def test_cli_refuses_non_loopback_host(self, logs, capsys):
        assert main(["serve", "--log-dir", str(logs), "--host", "0.0.0.0"]) == 2
