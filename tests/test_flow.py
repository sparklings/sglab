"""실행 진행 상태(흐름·지금 단계·필요한 조치). docs/decisions.md D46. 기록 파일과 progress.log 만 읽는다."""

from __future__ import annotations

import http.client
import json
import os
import threading
import time

import pytest
from test_jobs import Launcher, cfg

from sglab.flow import compute_flow
from sglab.jobs import JobManager
from sglab.server import make_server

FACTORY_YAML = """
blueprint:
  worker: foreman
  start:
    to: triage
  stages:
    triage: {worker: triager}
    spec: {worker: spec-writer}
    implement: {worker: implementer}
    review: {worker: reviewer}
    release: {worker: releaser}
"""


def make_run(tmp_path, *, logs=(), progress="", status=None, pending=None, factory=True, started="2026-12-26T10:00:00"):
    root = tmp_path / "fac"
    root.mkdir(exist_ok=True)
    if factory:
        (root / "factory.yaml").write_text(FACTORY_YAML, encoding="utf-8")
    d = tmp_path / "runs" / "r1"
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({"root": str(root), "request": "q", "startedAt": started}), encoding="utf-8")
    for i, (stage, cost, ms) in enumerate(logs, 1):
        (d / f"{i:02d}-{stage}-work.json").write_text(json.dumps({"stage": stage, "costUsd": cost, "durationMs": ms}), encoding="utf-8")
    (d / "progress.log").write_text(progress, encoding="utf-8")
    if status:
        data = {"status": status, "steps": []}
        if pending:
            data["pendingGate"] = pending
        (d / "run.json").write_text(json.dumps(data), encoding="utf-8")
    return d


def states(flow):
    return {s["name"]: s["state"] for s in flow["stages"]}


GATE = {"gate": "schema_signoff", "stage": "spec", "prompt": "승인?", "outputs": "approved"}


class TestFlow:
    def test_running_stage_is_the_last_started_without_finish(self, tmp_path):
        d = make_run(tmp_path, logs=[("triage", 0.1, 5000), ("spec", 0.2, 9000)],
                     progress="▶ triage (t) work …\n  ✓ triage work  5.0s  $0.1\n▶ spec (s) work …\n  ✓ spec work  9.0s  $0.2\n▶ implement (i) work …\n")
        f = compute_flow(d, running=True)
        assert states(f) == {"triage": "done", "spec": "done", "implement": "current", "review": "todo", "release": "todo"}
        assert f["current"] == "implement" and f["action"]["kind"] == "running"

    def test_costs_and_seconds_are_summed_per_stage(self, tmp_path):
        d = make_run(tmp_path, logs=[("triage", 0.1, 5000), ("spec", 0.2, 9000), ("spec", 0.3, 1000)])
        stage = {s["name"]: s for s in compute_flow(d, running=False)["stages"]}["spec"]
        assert stage["visits"] == 2 and stage["cost"] == pytest.approx(0.5) and stage["seconds"] == pytest.approx(10.0)

    def test_gate_pending_shows_the_gate_as_the_needed_action(self, tmp_path):
        d = make_run(tmp_path, logs=[("triage", 0.1, 1), ("spec", 0.2, 1)], status="gate-pending", pending=GATE)
        f = compute_flow(d, running=False)
        assert f["current"] == "spec" and states(f)["spec"] == "current"
        assert f["action"]["kind"] == "gate" and "schema_signoff" in f["action"]["text"]

    def test_completed_run_marks_unvisited_stages_skipped(self, tmp_path):
        d = make_run(tmp_path, logs=[("triage", 0, 1), ("implement", 0, 1), ("review", 0, 1)], status="completed")
        f = compute_flow(d, running=False)
        assert states(f) == {"triage": "done", "spec": "skipped", "implement": "done", "review": "done", "release": "skipped"}
        assert f["current"] is None and f["action"]["kind"] == "done"

    def test_failed_status_gives_a_failure_action(self, tmp_path):
        d = make_run(tmp_path, logs=[("triage", 0, 1)], status="agent-timeout")
        f = compute_flow(d, running=False)
        assert f["action"]["kind"] == "failed" and "agent-timeout" in f["action"]["text"]

    def test_cancelled_marker_gives_a_stopped_action(self, tmp_path):
        d = make_run(tmp_path, logs=[("triage", 0, 1)])
        (d / "job-end.json").write_text(json.dumps({"status": "cancelled", "at": "t"}), encoding="utf-8")
        assert compute_flow(d, running=False)["action"]["kind"] == "stopped"

    def test_revisited_stage_counts_visits(self, tmp_path):
        d = make_run(tmp_path, logs=[("implement", 0, 1), ("review", 0, 1), ("implement", 0, 1)], progress="▶ review (r) work …\n")
        f = compute_flow(d, running=True)
        assert {s["name"]: s["visits"] for s in f["stages"]}["implement"] == 2 and f["current"] == "review"

    def test_missing_factory_falls_back_to_visited_stages(self, tmp_path):
        d = make_run(tmp_path, logs=[("triage", 0, 1), ("spec", 0, 1)], factory=False)
        assert [s["name"] for s in compute_flow(d, running=False)["stages"]] == ["triage", "spec"]

    def test_elapsed_for_the_current_stage_uses_the_last_log_time(self, tmp_path):
        d = make_run(tmp_path, logs=[("triage", 0, 1)], progress="▶ spec (s) work …\n")
        old = time.time() - 120
        os.utime(d / "01-triage-work.json", (old, old))
        assert 110 <= compute_flow(d, running=True, now=time.time())["stageElapsedSec"] <= 130

    def test_unknown_stage_in_logs_is_appended(self, tmp_path):
        d = make_run(tmp_path, logs=[("mystery", 0, 1)])
        assert "mystery" in [s["name"] for s in compute_flow(d, running=False)["stages"]]


class Web:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.server = make_server(tmp_path / "runs", "127.0.0.1", 0, jobs=JobManager(cfg(tmp_path), Launcher()), token="t")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path)
        r = c.getresponse()
        out = (r.status, r.read().decode("utf-8"))
        c.close()
        return out

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def web(tmp_path):
    w = Web(tmp_path)
    yield w
    w.close()


class TestScreens:
    def test_run_page_shows_the_stepper_and_the_gate_banner(self, web):
        make_run(web.tmp, logs=[("triage", 0.1, 1), ("spec", 0.2, 1)], status="gate-pending", pending=GATE)
        code, html = web.get("/runs/r1")
        assert code == 200 and 'class="flow"' in html and 'class="step current"' in html and "지금 필요한 조치" in html
        assert "schema_signoff" in html

    def test_dashboard_row_shows_the_current_stage(self, web):
        make_run(web.tmp, logs=[("triage", 0.1, 1), ("spec", 0.2, 1)], status="gate-pending", pending=GATE)
        code, html = web.get("/")
        assert code == 200 and "지금: spec" in html

    def test_api_detail_has_flow(self, web):
        make_run(web.tmp, logs=[("triage", 0.1, 1)], status="completed")
        code, body = web.get("/api/runs/r1")
        assert code == 200 and json.loads(body)["flow"]["action"]["kind"] == "done"
