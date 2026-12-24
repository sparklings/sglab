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


HANDOFF = "    handoff:\n      worker: foreman\n      prompt: 결과를 요청자에게 요약해서 알리고, 변경된 파일 목록을 첨부한다.\n      to: end"

NESTED_HANDOFF = """    handoff:
      worker: reviewer
      start:
        to: {start}
      stages:
        a:
          worker: implementer
          prompt: a 단계
          to:
            - stage: b
              when: b 가 필요한 경우.
            - stage: end
              when: 바로 끝내도 되는 경우.
        b:
          worker: implementer
          prompt: b 단계
          to: end
      to: {outer}
"""

OUTER_LIST = "\n        - stage: end\n          when: 항상 끝낸다."


def nested_factory(factory_copy, start="a", outer="end"):
    """handoff 를 안쪽에 a -> (b | end) 를 가진 중첩 scope 로 바꾼다."""
    edit_text(factory_copy / "factory.yaml", HANDOFF, NESTED_HANDOFF.format(start=start, outer=outer).rstrip("\n"))
    return factory_copy


BASE = {"triage": ["implement"], "review": ["handoff"]}


class TestNestedScope:
    def test_enters_inner_start_and_follows_inner_edges(self, factory_copy):
        nested_factory(factory_copy)
        trace = simulate(factory_copy, Scenario(transitions={**BASE, "a": ["b"]}))
        assert trace.status == "completed"
        assert stages_of(trace) == ["triage", "implement", "review", "handoff", "a", "b"]

    def test_scope_path_is_recorded(self, factory_copy):
        nested_factory(factory_copy)
        trace = simulate(factory_copy, Scenario(transitions={**BASE, "a": ["b"]}))
        by_stage = {s.stage: s for s in trace.steps}
        assert by_stage["handoff"].scope == ()
        assert by_stage["a"].scope == ("handoff",)
        assert by_stage["b"].scope == ("handoff",)

    def test_inner_end_leaves_only_that_scope(self, factory_copy):
        # 안쪽 end 는 중첩 scope 만 끝낸다. 바깥 stage 의 to 로 이어진다.
        nested_factory(factory_copy, outer="\n        - stage: end\n          when: 항상 끝낸다.")
        trace = simulate(factory_copy, Scenario(transitions={**BASE, "a": ["end"], "handoff": ["end"]}))
        assert trace.status == "completed"
        assert stages_of(trace) == ["triage", "implement", "review", "handoff", "a"]
        assert trace.steps[3].chosen == "end"  # handoff 가 안쪽 scope 를 끝낸 뒤 고른 대상

    def test_outer_choice_after_scope_needs_scenario(self, factory_copy):
        nested_factory(factory_copy, outer="\n        - stage: end\n          when: 항상 끝낸다.")
        trace = simulate(factory_copy, Scenario(transitions={**BASE, "a": ["end"]}))
        assert trace.status == "stuck"
        assert "handoff" in trace.message

    def test_inner_start_list_uses_scope_start_key(self, factory_copy):
        nested_factory(factory_copy, start="\n        - stage: a\n          when: 항상 a 부터.")
        stuck = simulate(factory_copy, Scenario(transitions={**BASE, "a": ["end"]}))
        assert stuck.status == "stuck"
        assert "handoff/start" in stuck.message
        ok = simulate(factory_copy, Scenario(transitions={**BASE, "handoff/start": ["a"], "a": ["end"]}))
        assert ok.status == "completed"

    def test_inner_choice_must_be_inner_candidate(self, factory_copy):
        nested_factory(factory_copy)
        trace = simulate(factory_copy, Scenario(transitions={**BASE, "a": ["review"]}))
        assert trace.status == "invalid-choice"

    def test_step_limit_counts_inner_stages(self, factory_copy):
        nested_factory(factory_copy)
        trace = simulate(factory_copy, Scenario(transitions={**BASE, "a": ["b"]}, max_steps=5))
        assert trace.status == "step-limit"

    def test_format_indents_inner_stages(self, factory_copy):
        nested_factory(factory_copy)
        text = simulate(factory_copy, Scenario(transitions={**BASE, "a": ["b"]})).format()
        lines = {line.split()[1]: line for line in text.splitlines() if line.strip()[:1].isdigit()}
        assert lines["a"].index("a") > lines["handoff"].index("handoff")


def test_extends_stage_is_unsupported(factory_copy):
    # 공유 blueprint 는 내려받지 않으므로 따라갈 수 없다. 조용히 틀리게 돌지 않고 멈춘다.
    edit_text(
        factory_copy / "factory.yaml",
        HANDOFF,
        "    handoff:\n      extends: warp/handoff@1\n      to: end",
    )
    trace = simulate(factory_copy, Scenario(transitions=BASE))
    assert trace.status == "unsupported"
    assert "handoff" in trace.message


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
