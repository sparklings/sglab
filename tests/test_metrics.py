"""운영·관측(P5, D61): 알림 배너, 운영 지표, 기록 스키마 버전."""

from __future__ import annotations

import json

from test_runs import LOOP, write_run
from test_web import TOKEN, Web, web  # noqa: F401  (fixture 용)

from sglab.metrics import ALERT_STATUSES, compute_alerts, compute_metrics
from sglab.runs import RECORD_SCHEMA_VERSION, list_runs, summarize_run


def verify_step(passed, checks=None):
    checks = checks if checks is not None else [{"name": "pytest", "ok": passed, "detail": "", "blocking": True}]
    return {"stage": "verify", "chosen": "release_approval" if passed else "implement", "run": {"tool": "verify", "data": {"passed": passed, "checks": checks}}}


CLEAN = [("triage", "implement"), ("implement", "review"), ("review", "verify"), verify_step(True), ("release_approval", "release"), ("release", "handoff")]
REJECTED = [("triage", "implement"), ("implement", "review"), ("review", "implement"), ("implement", "review"), ("review", "verify"),
            verify_step(False), ("implement", "review"), ("review", "verify"),
            verify_step(True, [{"name": "pytest", "ok": True, "detail": "", "blocking": True}, {"name": "회귀 검사", "ok": False, "detail": "x", "blocking": False}])]


class TestSummaryFields:
    def test_counts_rejections_verify_failures_and_warnings(self, tmp_path):
        s = summarize_run(write_run(tmp_path, "a", steps=REJECTED, total=1.0))
        assert s.rejections == 1 and s.verify_failures == 1 and s.warnings == 1  # review → implement 가 수정 요청 한 번

    def test_clean_run_has_zeros(self, tmp_path):
        s = summarize_run(write_run(tmp_path, "a", steps=CLEAN, total=0.5))
        assert (s.rejections, s.verify_failures, s.warnings, s.failed_calls, s.overshoot) == (0, 0, 0, 0, 0.0)

    def test_failed_calls_overshoot_and_message_come_from_the_result(self, tmp_path):
        d = write_run(tmp_path, "a", steps=CLEAN, status="cost-limit", total=0.4, extra_run={"failedCalls": {"count": 2}, "overshootUsd": 0.1})
        r = json.loads((d / "run.json").read_text(encoding="utf-8"))
        r["message"] = "상한 도달"
        (d / "run.json").write_text(json.dumps(r), encoding="utf-8")
        s = summarize_run(d)
        assert s.failed_calls == 2 and s.overshoot == 0.1 and s.message == "상한 도달"

    def test_schema_version_defaults_to_zero_for_old_records(self, tmp_path):
        d = write_run(tmp_path, "a", steps=CLEAN, total=0.5)
        assert summarize_run(d).schema_version == 0
        r = json.loads((d / "run.json").read_text(encoding="utf-8"))
        r["schemaVersion"] = RECORD_SCHEMA_VERSION
        (d / "run.json").write_text(json.dumps(r), encoding="utf-8")
        assert summarize_run(d).schema_version == RECORD_SCHEMA_VERSION


def dicts(tmp_path):
    return [r.to_dict() for r in list_runs(tmp_path)]


class TestMetrics:
    def seed(self, tmp_path):
        write_run(tmp_path, "20261225-090000", steps=CLEAN, total=0.4)
        write_run(tmp_path, "20261225-100000", steps=REJECTED, total=1.0)
        write_run(tmp_path, "20261225-110000", steps=CLEAN[:3], status="cost-limit", total=0.3)
        write_run(tmp_path, "20261225-120000", logs=[("triage", "work", 0.1)])  # 중단됨

    def test_rates_and_counts(self, tmp_path):
        self.seed(tmp_path)
        m = compute_metrics(dicts(tmp_path))
        assert m["runs"] == 4 and m["statusCounts"]["completed"] == 2 and m["statusCounts"]["cost-limit"] == 1
        assert m["reviewRejection"] == {"count": 1, "of": 3}  # review 에 닿은 실행 3개 중 수정 요청이 있던 것 1개
        assert m["verifyFailure"] == {"count": 1, "of": 2}
        assert m["regressionWarning"] == {"count": 1, "of": 2}
        assert m["completion"] == {"count": 2, "of": 3}  # 끝난 실행(중단 제외) 중 완료
        assert abs(m["avgCostCompleted"] - 0.7) < 1e-9

    def test_cost_trend_is_oldest_first_and_limited(self, tmp_path):
        for i in range(12):
            write_run(tmp_path, f"20261225-{i:06d}", steps=CLEAN, total=float(i))
        trend = compute_metrics(dicts(tmp_path))["costTrend"]
        assert len(trend) == 10 and trend[0]["cost"] == 2.0 and trend[-1]["cost"] == 11.0

    def test_empty(self):
        m = compute_metrics([])
        assert m["runs"] == 0 and m["completion"] == {"count": 0, "of": 0} and m["costTrend"] == [] and m["avgCostCompleted"] is None

    def test_legacy_records_are_counted(self, tmp_path):
        write_run(tmp_path, "a", steps=CLEAN, total=0.1)
        assert compute_metrics(dicts(tmp_path))["legacyRecords"] == 1


class TestAlerts:
    def test_failure_statuses_raise_alerts_with_a_hint(self, tmp_path):
        write_run(tmp_path, "20261225-090000", steps=CLEAN, total=0.4)
        write_run(tmp_path, "20261225-100000", steps=CLEAN[:2], status="cost-limit", total=0.3)
        write_run(tmp_path, "20261225-110000", steps=CLEAN[:2], status="agent-timeout", total=0.1)
        alerts = compute_alerts(dicts(tmp_path))
        assert [a["runId"] for a in alerts] == ["20261225-110000", "20261225-100000"]  # 최신 먼저
        assert alerts[0]["status"] == "agent-timeout" and "timeout" in alerts[0]["hint"] and alerts[1]["hint"]

    def test_user_cancel_gates_and_running_do_not_alert(self, tmp_path):
        for i, st in enumerate(["completed", "cancelled", "gate-pending"]):
            write_run(tmp_path, f"2026122{i}-000000", steps=CLEAN[:1], status=st)
        assert compute_alerts(dicts(tmp_path)) == []
        for st in ("cost-limit", "agent-timeout", "agent-error", "review-limit", "blocked", "verify-failed", "step-limit", "interrupted"):
            assert st in ALERT_STATUSES

    def test_only_recent_runs_alert(self, tmp_path):
        write_run(tmp_path, "20261201-000000", steps=CLEAN[:1], status="agent-error")
        for i in range(10):
            write_run(tmp_path, f"2026122{i % 10}-1{i:05d}", steps=CLEAN, total=0.1)
        assert compute_alerts(dicts(tmp_path)) == []  # 최신 10개 밖의 옛 실패는 배너에 올리지 않는다

    def test_a_resumed_run_that_completed_has_no_alert(self, tmp_path):
        write_run(tmp_path, "a", steps=CLEAN, status="completed", total=0.1)
        assert compute_alerts(dicts(tmp_path)) == []

    def test_overshoot_is_mentioned(self, tmp_path):
        write_run(tmp_path, "a", steps=CLEAN[:2], status="cost-limit", total=0.4, extra_run={"overshootUsd": 0.1})
        assert "0.1000" in compute_alerts(dicts(tmp_path))[0]["detail"]


class TestApiAndDashboard:
    def seed(self, tmp_path):
        runs = tmp_path / "runs"
        write_run(runs, "20261225-090000", steps=CLEAN, total=0.4)
        write_run(runs, "20261225-100000", steps=CLEAN[:2], status="cost-limit", total=0.3, request="<i>큰</i> 요청")

    def test_api_metrics(self, web, tmp_path):
        self.seed(tmp_path)
        code, _, body = web.request("GET", "/api/metrics")
        data = json.loads(body)
        assert code == 200 and data["metrics"]["runs"] == 2 and data["alerts"][0]["runId"] == "20261225-100000"

    def test_dashboard_shows_banner_and_metrics_escaped(self, web, tmp_path):
        self.seed(tmp_path)
        _, _, html = web.request("GET", "/")
        assert 'class="alerts"' in html and "cost-limit" in html and "운영 지표" in html
        assert "<i>큰</i>" not in html

    def test_no_banner_when_all_is_well(self, web, tmp_path):
        write_run(tmp_path / "runs", "20261225-090000", steps=CLEAN, total=0.4)
        _, _, html = web.request("GET", "/")
        assert 'class="alerts"' not in html and "운영 지표" in html

    def test_gate_form_offers_a_version_bump_choice_on_release_signoff(self, web, tmp_path):
        from test_jobs import write_run as write_gate
        d = write_gate(tmp_path, "20261225-100000")
        p = json.loads((d / "run.json").read_text(encoding="utf-8"))
        p["pendingGate"] |= {"gate": "release_signoff", "stage": "release_approval", "outputs": "'approved'(릴리즈)"}
        (d / "run.json").write_text(json.dumps(p), encoding="utf-8")
        _, _, html = web.request("GET", "/runs/20261225-100000")
        assert "approved patch" in html and "approved minor" in html


class TestSchemaVersionWritten:
    def test_logs_meta_and_result_carry_the_version(self, tmp_path):
        from test_run import FULL, FakeAgent, FakeTools, make, run
        agent = FakeAgent(FULL)
        executor = make(tmp_path, agent, tools=FakeTools())
        run(executor)
        log = json.loads((tmp_path / "log" / "01-triage-work.json").read_text(encoding="utf-8"))
        assert log["schemaVersion"] == RECORD_SCHEMA_VERSION
