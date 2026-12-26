"""실행 목록에 실제로 쓴 모델 표시(D67). 모델을 안 정하면 기록의 `model` 은 null 이라 "기본" 으로만 보였다."""

import json

from sglab import ui
from sglab.runs import format_runs, summarize_run


def call(d, n, stage, models, kind="work", cost=0.1):
    (d / f"{n:02d}-{stage}-{kind}.json").write_text(json.dumps({"stage": stage, "kind": kind, "costUsd": cost, "models": models}), encoding="utf-8")


def make(tmp_path, model=None):
    d = tmp_path / "r1"
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"request": "요청", "model": model}), encoding="utf-8")
    return d


def m(name, cost):
    return {"model": name, "costUsd": cost}


class TestSummarize:
    def test_aggregates_models_by_cost_across_calls(self, tmp_path):
        d = make(tmp_path)
        call(d, 1, "triage", [m("claude-haiku-5-5", 0.0004), m("claude-fable-5-2", 0.6)])
        call(d, 2, "spec", [m("claude-fable-5-2", 0.4)], kind="decide")
        s = summarize_run(d)
        assert [x["model"] for x in s.models] == ["claude-fable-5-2", "claude-haiku-5-5"]
        assert s.models[0]["costUsd"] == 1.0

    def test_no_model_info_gives_empty_list(self, tmp_path):
        d = make(tmp_path)
        (d / "01-triage-work.json").write_text(json.dumps({"stage": "triage", "kind": "work", "costUsd": 0.1}), encoding="utf-8")
        assert summarize_run(d).models == []

    def test_to_dict_exposes_models(self, tmp_path):
        d = make(tmp_path)
        call(d, 1, "triage", [m("a", 0.1)])
        assert summarize_run(d).to_dict()["models"] == [{"model": "a", "costUsd": 0.1}]

    def test_text_output_lists_models(self, tmp_path):
        d = make(tmp_path)
        call(d, 1, "triage", [m("claude-sonnet-5-5", 0.2)])
        assert "모델: claude-sonnet-5-5 $0.2000" in format_runs([summarize_run(d)])


class TestUi:
    def row(self, models, model=""):
        return {"id": "r1", "request": "x", "status": "completed", "cost": 1, "calls": 1, "loops": 0, "path": [], "model": model, "models": models}

    def test_runs_table_shows_used_models(self):
        html = ui._runs_table([self.row([m("claude-sonnet-5-5", 0.9)], "claude-sonnet-5-5")])
        assert "claude-sonnet-5-5" in html and "기본 모델" not in html

    def test_unpinned_run_is_marked_default(self):
        html = ui._runs_table([self.row([m("claude-fable-5-2", 0.9)])])
        assert "claude-fable-5-2" in html and "기본 모델" in html

    def test_run_without_model_info(self):
        assert "–" in ui._runs_table([self.row([])])
