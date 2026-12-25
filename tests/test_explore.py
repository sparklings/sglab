"""탐색 모드(모든 경로 열거) 테스트. docs/decisions.md D25 참고."""

from __future__ import annotations

import pytest
from helpers import edit_text
from test_runtime import HANDOFF, nested_factory

from sglab.cli import main
from sglab.explore import explore
from sglab.runtime import ScenarioError


def sorted_paths(result) -> list[list[str]]:
    return sorted(result.paths)


class TestOperatingFactory:
    """memo-app: triage -> {spec, implement, handoff}, spec -> {spec, implement},
    implement -> review, review -> {implement, handoff}, handoff -> end."""

    def test_enumerates_every_simple_path_to_end(self, memo_app):
        result = explore(memo_app)
        assert sorted_paths(result) == [
            ["triage", "handoff"],
            ["triage", "implement", "review", "handoff"],
            ["triage", "spec", "implement", "review", "handoff"],
        ]
        assert result.can_complete and not result.truncated

    def test_finds_both_loops_and_they_are_escapable(self, memo_app):
        loops = {tuple(sorted(lp.stages)): lp for lp in explore(memo_app).loops}
        assert set(loops) == {("spec",), ("implement", "review")}
        assert all(lp.escapable for lp in loops.values())

    def test_healthy_factory_has_no_traps_or_unreachable(self, memo_app):
        result = explore(memo_app)
        assert result.traps == [] and result.unreachable == [] and result.unsupported == []
        assert result.ok

    def test_limit_truncates_paths_but_not_verdict(self, memo_app):
        result = explore(memo_app, limit=1)
        assert len(result.paths) == 1 and result.truncated
        assert result.can_complete and len(result.loops) == 2  # 판정과 순환 분석은 상한과 무관


class TestBrokenShapes:
    def test_trap_is_reported_with_its_stages(self, factory_copy):
        # review 가 implement 로만 가면 spec, implement, review 는 end 로 갈 수 없다.
        edit_text(
            factory_copy / "factory.yaml",
            "        - stage: handoff\n          when: 수정 없이 통과한 경우.\n",
            "",
        )
        result = explore(factory_copy)
        assert result.traps == ["implement", "review", "spec"]
        assert not result.ok and result.can_complete  # triage -> handoff 경로는 있다
        trapped = [lp for lp in result.loops if not lp.escapable]
        assert {s for lp in trapped for s in lp.stages} == {"spec", "implement", "review"}

    def test_unreachable_stage_is_listed(self, factory_copy):
        edit_text(
            factory_copy / "factory.yaml",
            "        - stage: spec\n          when: 새 기능이거나 SQLite 스키마 또는 공개 API가 바뀌는 경우.\n",
            "",
        )
        result = explore(factory_copy)
        assert result.unreachable == ["spec"]
        assert result.ok  # 도달 불가는 스펙이 허용한다(정보)

    def test_extends_stage_is_unsupported_and_not_a_trap(self, factory_copy):
        edit_text(factory_copy / "factory.yaml", HANDOFF, "    handoff:\n      extends: warp/handoff@1\n      to: end")
        result = explore(factory_copy)
        assert result.unsupported == ["handoff"]
        assert result.traps == []
        assert not result.can_complete and not result.ok  # end 까지 가려면 공유 blueprint 를 지나야 한다

    def test_refuses_invalid_factory(self, factory_copy):
        (factory_copy / "stages" / "review.md").unlink()
        with pytest.raises(ScenarioError, match="검증 오류"):
            explore(factory_copy)


class TestNested:
    def test_inner_end_leaves_scope_and_paths_use_scope_prefix(self, factory_copy):
        nested_factory(factory_copy)
        result = explore(factory_copy)
        # (triage 쪽 3가지) x (안쪽 a | a->b)
        heads = [["triage"], ["triage", "implement", "review"], ["triage", "spec", "implement", "review"]]
        expected = sorted(
            [*head, "handoff", *inner]
            for head in ([["triage"]] + heads[1:])
            for inner in (["handoff/a"], ["handoff/a", "handoff/b"])
        )
        assert sorted_paths(result) == expected

    def test_nested_stages_are_not_unreachable(self, factory_copy):
        nested_factory(factory_copy)
        assert explore(factory_copy).unreachable == []

    def test_outer_edge_after_scope_is_followed(self, factory_copy):
        # 안쪽이 끝난 뒤 바깥 to 가 implement 로 되돌아가면 순환이 하나 더 생긴다.
        nested_factory(
            factory_copy,
            outer="\n        - stage: implement\n          when: 다시 구현한다.\n        - stage: end\n          when: 끝낸다.",
        )
        loops = [set(lp.stages) for lp in explore(factory_copy).loops]
        assert {"implement", "review", "handoff", "handoff/a", "handoff/b"} in loops
        assert {"spec"} in loops


class TestFormat:
    def test_text_has_sections(self, memo_app):
        text = explore(memo_app).format()
        for needle in ("완료 경로 3개", "triage → handoff", "spec → spec", "implement ⇄ review", "막다른 stage: 없음"):
            assert needle in text

    def test_three_or_more_stage_loop_is_not_drawn_as_an_ordered_chain(self, factory_copy):
        nested_factory(factory_copy, outer="\n        - stage: implement\n          when: 다시.\n        - stage: end\n          when: 끝.")
        text = explore(factory_copy).format()
        assert "묶음 {" in text

    def test_truncation_is_announced(self, memo_app):
        assert "일부만" in explore(memo_app, limit=1).format()


class TestCli:
    def test_ok_exits_zero(self, capsys, memo_app):
        assert main(["explore", str(memo_app)]) == 0
        assert "완료 경로 3개" in capsys.readouterr().out

    def test_trap_exits_one(self, capsys, factory_copy):
        edit_text(factory_copy / "factory.yaml", "        - stage: handoff\n          when: 수정 없이 통과한 경우.\n", "")
        assert main(["explore", str(factory_copy)]) == 1
        assert "막다른 stage" in capsys.readouterr().out

    def test_invalid_factory_exits_two(self, capsys, factory_copy):
        (factory_copy / "stages" / "review.md").unlink()
        assert main(["explore", str(factory_copy)]) == 2
        assert "탐색하지 못했습니다" in capsys.readouterr().err

    @pytest.mark.parametrize("value", ["0", "-1"])
    def test_bad_limit_exits_two(self, capsys, memo_app, value):
        assert main(["explore", str(memo_app), "--limit", value]) == 2
        assert "limit" in capsys.readouterr().err


class TestJsonOutput:
    """`explore --format json`: 키 이름은 공개 계약이다(docs/usage.md)."""

    def run(self, capsys, *argv):
        import json

        code = main(["explore", *argv, "--format", "json"])
        out = capsys.readouterr()
        return code, (json.loads(out.out) if out.out.strip() else None), out.err

    def test_healthy_factory(self, capsys, memo_app):
        code, data, _ = self.run(capsys, str(memo_app))
        assert code == 0
        assert set(data) == {
            "root", "ok", "canComplete", "truncated", "reachableStages",
            "paths", "loops", "traps", "unreachable", "unsupported",
        }
        assert data["ok"] is True and data["canComplete"] is True and data["truncated"] is False
        assert data["reachableStages"] == 5
        assert sorted(data["paths"]) == [
            ["triage", "handoff"],
            ["triage", "implement", "review", "handoff"],
            ["triage", "spec", "implement", "review", "handoff"],
        ]
        loops = {tuple(sorted(lp["stages"])): lp["escapable"] for lp in data["loops"]}
        assert loops == {("spec",): True, ("implement", "review"): True}
        assert data["traps"] == [] and data["unreachable"] == [] and data["unsupported"] == []

    def test_trap_exits_one_and_is_listed(self, capsys, factory_copy):
        edit_text(factory_copy / "factory.yaml", "        - stage: handoff\n          when: 수정 없이 통과한 경우.\n", "")
        code, data, _ = self.run(capsys, str(factory_copy))
        assert code == 1
        assert data["ok"] is False and data["traps"] == ["implement", "review", "spec"]
        assert all(lp["escapable"] is False for lp in data["loops"])

    def test_truncation_flag(self, capsys, memo_app):
        _, data, _ = self.run(capsys, str(memo_app), "--limit", "1")
        assert data["truncated"] is True and len(data["paths"]) == 1

    def test_input_error_is_not_json_and_exits_two(self, capsys, factory_copy):
        (factory_copy / "stages" / "review.md").unlink()
        code, data, err = self.run(capsys, str(factory_copy))
        assert code == 2 and data is None
        assert "탐색하지 못했습니다" in err
