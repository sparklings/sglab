"""`sglab runs` 실행 기록 요약 테스트. docs/decisions.md D33."""

from __future__ import annotations

import json

from sglab.cli import main
from sglab.runs import list_runs, summarize_run


def write_run(base, name, *, steps=None, logs=(), status="completed", total=None, request="요청 문장", extra_run=None):
    """실행 기록 폴더 하나를 만든다. steps 가 None 이면 run.json 이 없는(중단된) 기록."""
    d = base / name
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({"request": request, "model": "m", "startedAt": "2026-12-25T10:00:00"}), encoding="utf-8")
    for i, (stage, kind, cost) in enumerate(logs, 1):
        (d / f"{i:02d}-{stage}-{kind}.json").write_text(json.dumps({"stage": stage, "kind": kind, "costUsd": cost}), encoding="utf-8")
    if steps is not None:
        run = {"totalCostUsd": total, "agentCalls": len(logs), **(extra_run or {})}
        payload = {"status": status, "request": request, "steps": [s if isinstance(s, dict) else {"stage": s[0], "chosen": s[1]} for s in steps], "run": run}
        (d / "run.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return d


LOOP = [("triage", "spec"), ("spec", "implement"), ("implement", "review"), ("review", "implement"),
        ("implement", "review"), ("review", "handoff"), ("handoff", "end")]


class TestSummarize:
    def test_completed_run_has_path_cost_loops_and_verdicts(self, tmp_path):
        d = write_run(tmp_path, "20261225-100000", steps=LOOP, total=0.5, logs=[("triage", "work", 0.1)] * 3)
        s = summarize_run(d)
        assert s.status == "completed"
        assert s.path == ["triage", "spec", "implement", "review", "implement", "review", "handoff"]
        assert s.loops == 2  # implement·review 가 한 번씩 다시 방문됨
        assert s.verdicts == ["implement", "handoff"]
        assert s.cost == 0.5 and s.calls == 3 and s.request == "요청 문장"

    def test_run_without_run_json_is_incomplete_and_uses_log_files(self, tmp_path):
        logs = [("triage", "work", 0.01), ("spec", "work", 0.02), ("spec", "gate", None), ("spec", "decide", 0.005)]
        s = summarize_run(write_run(tmp_path, "a", logs=logs))
        assert s.status == "incomplete"
        assert s.path == ["triage", "spec"]
        assert round(s.cost, 4) == 0.035 and s.calls == 3  # gate 응답은 에이전트 호출이 아니다

    def test_replayed_cost_is_reported_separately(self, tmp_path):
        d = write_run(tmp_path, "a", steps=LOOP, total=0.5, extra_run={"replayedCalls": 3, "newCostUsd": 0.2})
        s = summarize_run(d)
        assert s.replayed == 3 and s.new_cost == 0.2

    def test_long_request_is_kept_whole_in_data(self, tmp_path):
        s = summarize_run(write_run(tmp_path, "a", steps=LOOP, total=0, request="가" * 500))
        assert len(s.request) == 500


class TestList:
    def test_newest_first_and_skips_folders_without_meta(self, tmp_path):
        write_run(tmp_path, "20261225-090000", steps=LOOP, total=0)
        write_run(tmp_path, "20261225-110000", steps=LOOP, total=0)
        (tmp_path / "stray").mkdir()
        assert [s.id for s in list_runs(tmp_path)] == ["20261225-110000", "20261225-090000"]

    def test_missing_folder_gives_empty_list(self, tmp_path):
        assert list_runs(tmp_path / "none") == []

    def test_limit(self, tmp_path):
        for n in range(5):
            write_run(tmp_path, f"2026122{n}-000000", steps=LOOP, total=0)
        assert len(list_runs(tmp_path, limit=2)) == 2


class TestCli:
    def test_text_output_has_one_line_per_run(self, tmp_path, capsys):
        write_run(tmp_path, "20261225-100000", steps=LOOP, total=0.5, logs=[("triage", "work", 0.1)])
        assert main(["runs", "--log-dir", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        assert "20261225-100000" in out and "completed" in out and "$0.5" in out and "루프 2" in out

    def test_json_output(self, tmp_path, capsys):
        write_run(tmp_path, "20261225-100000", steps=LOOP, total=0.5)
        assert main(["runs", "--log-dir", str(tmp_path), "--format", "json"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data[0]["id"] == "20261225-100000" and data[0]["loops"] == 2 and data[0]["verdicts"] == ["implement", "handoff"]

    def test_empty_folder_says_so_and_exits_zero(self, tmp_path, capsys):
        assert main(["runs", "--log-dir", str(tmp_path / "none")]) == 0
        assert "기록이 없습니다" in capsys.readouterr().out


class TestPrune:
    def _make(self, tmp_path, n=5):
        for i in range(n):
            write_run(tmp_path, f"2026122{i}-000000", steps=LOOP, total=0)

    def test_plan_keeps_newest_and_selects_older_finished_runs(self, tmp_path):
        from sglab.runs import plan_prune
        self._make(tmp_path)
        assert [s.id for s in plan_prune(tmp_path, keep=2)] == ["20261222-000000", "20261221-000000", "20261220-000000"]

    def test_incomplete_runs_are_kept_because_they_can_be_resumed(self, tmp_path):
        from sglab.runs import plan_prune
        self._make(tmp_path, 3)
        write_run(tmp_path, "20261219-000000", logs=[("triage", "work", 0.1)])  # run.json 없음
        assert "20261219-000000" not in [s.id for s in plan_prune(tmp_path, keep=1)]
        assert "20261219-000000" in [s.id for s in plan_prune(tmp_path, keep=1, include_incomplete=True)]

    def test_keep_must_be_at_least_one(self, tmp_path):
        import pytest
        from sglab.runs import plan_prune
        with pytest.raises(ValueError):
            plan_prune(tmp_path, keep=0)

    def test_cli_without_yes_only_lists(self, tmp_path, capsys):
        self._make(tmp_path)
        assert main(["runs", "--log-dir", str(tmp_path), "--prune", "--keep", "2"]) == 0
        assert "3개" in capsys.readouterr().out
        assert len(list(tmp_path.iterdir())) == 5

    def test_cli_with_yes_deletes_only_selected_folders(self, tmp_path, capsys):
        self._make(tmp_path)
        (tmp_path / "stray").mkdir()  # meta.json 이 없는 폴더는 건드리지 않는다
        assert main(["runs", "--log-dir", str(tmp_path), "--prune", "--keep", "2", "--yes"]) == 0
        assert sorted(p.name for p in tmp_path.iterdir()) == ["20261223-000000", "20261224-000000", "stray"]

    def test_prune_needs_keep(self, tmp_path, capsys):
        assert main(["runs", "--log-dir", str(tmp_path), "--prune"]) == 2


class TestDeliverableFields:
    def test_commit_tag_and_release_are_read_from_run_json(self, tmp_path):
        d = write_run(tmp_path, "a", steps=LOOP, total=0)
        data = json.loads((d / "run.json").read_text(encoding="utf-8"))
        data["deliverable"] = {"commit": "abc123", "tag": "run/a", "base": None, "changedFiles": 3}
        data["steps"].append({"stage": "release", "chosen": "handoff", "run": {"tool": "custom", "data": {"version": "v0.2", "archive": "x.zip"}}})
        (d / "run.json").write_text(json.dumps(data), encoding="utf-8")
        s = summarize_run(d)
        assert (s.commit, s.tag, s.release) == ("abc123", "run/a", "v0.2")
        assert s.to_dict()["release"] == "v0.2"

    def test_absent_when_not_recorded(self, tmp_path):
        s = summarize_run(write_run(tmp_path, "a", steps=LOOP, total=0))
        assert (s.commit, s.tag, s.release) == (None, None, None)

    def test_text_shows_release_and_tag(self, tmp_path, capsys):
        d = write_run(tmp_path, "a", steps=LOOP, total=0)
        data = json.loads((d / "run.json").read_text(encoding="utf-8"))
        data["deliverable"] = {"commit": "abcdef123456", "tag": "run/a"}
        (d / "run.json").write_text(json.dumps(data), encoding="utf-8")
        assert main(["runs", "--log-dir", str(tmp_path)]) == 0
        assert "run/a" in capsys.readouterr().out
