"""미니 런타임(blueprint 시뮬레이터) 테스트. docs/decisions.md D19~D22 참고."""

from __future__ import annotations

import pytest
from helpers import edit_text

from sglab.cli import main
from sglab.runtime import Scenario, ScenarioError, simulate


def stages_of(trace) -> list[str]:
    return [s.stage for s in trace.steps]


def test_straight_path_without_spec(memo_app):
    scenario = Scenario(transitions={"triage": ["implement"], "review": ["handoff"]})
    trace = simulate(memo_app, scenario)
    assert trace.status == "completed"
    assert stages_of(trace) == ["triage", "implement", "review", "handoff"]
    assert [s.worker for s in trace.steps] == ["triager", "implementer", "reviewer", "foreman"]


def test_revise_loop_consumes_choices_in_order(memo_app):
    scenario = Scenario(
        transitions={
            "triage": ["spec"],
            "spec": ["spec", "implement"],  # 한 번 수정한 뒤 승인
            "review": ["implement", "handoff"],  # 한 번 되돌린 뒤 통과
        },
        gates={"schema_signoff": ["revise", "approved"]},
    )
    trace = simulate(memo_app, scenario)
    assert trace.status == "completed"
    assert stages_of(trace) == [
        "triage", "spec", "spec", "implement", "review", "implement", "review", "handoff",
    ]
    # 게이트 응답은 해당 stage 를 방문할 때마다 순서대로 기록된다.
    spec_steps = [s for s in trace.steps if s.stage == "spec"]
    assert [s.gates for s in spec_steps] == [
        {"schema_signoff": "revise"},
        {"schema_signoff": "approved"},
    ]


def test_unconditional_edge_needs_no_scenario_entry(memo_app):
    # implement 는 `to: review`(문자열) 이므로 시나리오에 없어도 된다.
    trace = simulate(memo_app, Scenario(transitions={"triage": ["implement"], "review": ["handoff"]}))
    assert "implement" in stages_of(trace)


def test_missing_choice_stops_as_stuck(memo_app):
    trace = simulate(memo_app, Scenario(transitions={}))
    assert trace.status == "stuck"
    assert stages_of(trace) == ["triage"]
    assert "triage" in trace.message


def test_choice_not_among_candidates_is_rejected(memo_app):
    trace = simulate(memo_app, Scenario(transitions={"triage": ["review"]}))
    assert trace.status == "invalid-choice"
    assert "review" in trace.message


def test_endless_review_loop_hits_step_limit(memo_app):
    scenario = Scenario(
        transitions={"triage": ["implement"], "review": ["implement"] * 100},
        max_steps=10,
    )
    trace = simulate(memo_app, scenario)
    assert trace.status == "step-limit"
    assert len(trace.steps) == 10


def test_format_shows_path(memo_app):
    trace = simulate(memo_app, Scenario(transitions={"triage": ["implement"], "review": ["handoff"]}))
    text = trace.format()
    assert "triage" in text and "handoff" in text and "completed" in text


def test_refuses_invalid_factory(factory_copy):
    (factory_copy / "stages" / "review.md").unlink()
    with pytest.raises(ScenarioError, match="검증 오류"):
        simulate(factory_copy, Scenario())


def test_nested_scope_is_unsupported(factory_copy):
    # 인라인 중첩 scope 는 지원하지 않는다고 분명히 알려야 한다(조용히 틀리게 돌지 않는다).
    edit_text(
        factory_copy / "factory.yaml",
        "    handoff:\n      worker: foreman\n      prompt: 결과를 요청자에게 요약해서 알리고, 변경된 파일 목록을 첨부한다.\n      to: end",
        "    handoff:\n      worker: reviewer\n      start:\n        to: inner\n      stages:\n        inner:\n          worker: implementer\n          prompt: x\n          to: end\n      to: end",
    )
    trace = simulate(factory_copy, Scenario(transitions={"triage": ["implement"], "review": ["handoff"]}))
    assert trace.status == "unsupported"


class TestScenarioFile:
    def write(self, tmp_path, text):
        path = tmp_path / "s.yaml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_load(self, tmp_path):
        s = Scenario.load(self.write(tmp_path, "transitions:\n  triage: [spec]\ngates:\n  g: [approved]\nmaxSteps: 7\n"))
        assert s.transitions == {"triage": ["spec"]}
        assert s.gates == {"g": ["approved"]}
        assert s.max_steps == 7

    @pytest.mark.parametrize(
        "text",
        [
            "transitions: [a]\n",  # 매핑이 아님
            "transitions:\n  triage: spec\n",  # 목록이 아님
            "gates:\n  g: [1]\n",  # 문자열이 아님
            "maxSteps: 0\n",
            "maxSteps: many\n",
            "unknown: 1\n",  # 오타를 조용히 무시하지 않는다
        ],
    )
    def test_bad_scenario_rejected(self, tmp_path, text):
        with pytest.raises(ScenarioError):
            Scenario.load(self.write(tmp_path, text))


class TestCli:
    def write(self, tmp_path, text):
        path = tmp_path / "s.yaml"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_completed_exits_zero(self, capsys, memo_app, tmp_path):
        sc = self.write(tmp_path, "transitions:\n  triage: [implement]\n  review: [handoff]\n")
        code = main(["simulate", str(memo_app), "--scenario", sc])
        out = capsys.readouterr().out
        assert code == 0
        assert "triage" in out and "completed" in out

    def test_not_completed_exits_one(self, capsys, memo_app, tmp_path):
        sc = self.write(tmp_path, "transitions: {}\n")
        assert main(["simulate", str(memo_app), "--scenario", sc]) == 1
        assert "stuck" in capsys.readouterr().out

    def test_bad_scenario_exits_two(self, capsys, memo_app, tmp_path):
        sc = self.write(tmp_path, "unknown: 1\n")
        assert main(["simulate", str(memo_app), "--scenario", sc]) == 2
        assert "실행하지 못했습니다" in capsys.readouterr().err

    def test_invalid_factory_exits_two(self, capsys, factory_copy, tmp_path):
        (factory_copy / "stages" / "review.md").unlink()
        sc = self.write(tmp_path, "transitions: {}\n")
        assert main(["simulate", str(factory_copy), "--scenario", sc]) == 2


def test_example_scenario_completes_on_operating_factory():
    """저장소의 예제 시나리오가 운영 팩토리(factory/)에서 end 까지 간다."""
    from pathlib import Path

    root = Path(__file__).resolve().parent
    trace = simulate(root.parent / "factory", Scenario.load(root / "fixtures" / "scenarios" / "memo-app-revise.yaml"))
    assert trace.status == "completed"
    assert len(trace.steps) == 8
