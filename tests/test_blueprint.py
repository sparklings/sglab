"""SPEC §5.3 blueprint 그래프 규칙 테스트."""

from __future__ import annotations

from helpers import codes, diags, mutate_yaml


def bp(root):
    return [d for d in diags(root) if d.code.startswith("bp.")]


def stages(data):
    return data["blueprint"]["stages"]


def test_memo_app_blueprint_is_clean(memo_app):
    assert bp(memo_app) == []


def test_root_worker_must_be_foreman(factory_copy):
    mutate_yaml(factory_copy / "factory.yaml", lambda d: d["blueprint"].update(worker="triager"))
    assert "bp.root-worker-not-foreman" in codes(factory_copy)


def test_root_worker_unknown(factory_copy):
    mutate_yaml(factory_copy / "factory.yaml", lambda d: d["blueprint"].update(worker="ghost"))
    assert "inv.ref-unknown" in codes(factory_copy)


def test_stage_worker_unknown(factory_copy):
    mutate_yaml(factory_copy / "factory.yaml", lambda d: stages(d)["triage"].update(worker="ghost"))
    assert "inv.ref-unknown" in codes(factory_copy)


def test_edge_to_unknown_stage(factory_copy):
    mutate_yaml(factory_copy / "factory.yaml", lambda d: stages(d)["implement"].update(to="nowhere"))
    assert "bp.edge-unknown-target" in codes(factory_copy)


def test_start_cannot_point_to_end(factory_copy):
    mutate_yaml(factory_copy / "factory.yaml", lambda d: d["blueprint"]["start"].update(to="end"))
    assert "bp.start-to-end" in codes(factory_copy)


def test_start_to_unknown_stage(factory_copy):
    mutate_yaml(factory_copy / "factory.yaml", lambda d: d["blueprint"]["start"].update(to="nowhere"))
    assert "bp.edge-unknown-target" in codes(factory_copy)


def test_end_must_be_reachable(factory_copy):
    # handoff 가 end 대신 review 로 돌아가면 어떤 경로로도 end 에 닿지 못한다.
    mutate_yaml(factory_copy / "factory.yaml", lambda d: stages(d)["handoff"].update(to="review"))
    found = codes(factory_copy)
    assert "bp.end-unreachable" in found
    assert "bp.stage-dead-end" in found  # 확장 검사: 순환에 갇힌 stage 들


def test_duplicate_stage_name_across_nested_scope(factory_copy):
    def add_nested(d):
        stages(d)["implement"] = {
            "worker": "implementer",
            "start": {"to": "triage"},  # 'triage' 는 루트 scope 에 이미 있다
            "stages": {"triage": {"worker": "implementer", "prompt": "x", "to": "end"}},
            "to": "review",
        }

    mutate_yaml(factory_copy / "factory.yaml", add_nested)
    assert "bp.stage-name-duplicate" in codes(factory_copy)


def test_nested_scope_is_checked_independently(factory_copy):
    # 중첩 scope 안에서 end 로 갈 수 없으면 그 scope 만의 오류다.
    def add_nested(d):
        stages(d)["implement"] = {
            "worker": "implementer",
            "start": {"to": "code"},
            "stages": {"code": {"worker": "implementer", "prompt": "x", "to": "code"}},
            "to": "review",
        }

    mutate_yaml(factory_copy / "factory.yaml", add_nested)
    found = [d for d in diags(factory_copy) if d.code == "bp.end-unreachable"]
    assert [d.pointer for d in found] == ["/blueprint/stages/implement"]


def test_disconnected_stage_is_allowed_but_reported(factory_copy):
    mutate_yaml(
        factory_copy / "factory.yaml",
        lambda d: stages(d).update(orphan={"worker": "reviewer", "prompt": "x", "to": "end"}),
    )
    found = diags(factory_copy)
    assert any(d.code == "bp.stage-disconnected" and d.severity == "info" for d in found)
    assert not any(d.severity == "error" for d in found)


def test_prompt_file_missing(factory_copy):
    (factory_copy / "stages" / "review.md").unlink()
    assert "bp.prompt-file-missing" in codes(factory_copy)


def test_prompt_file_outside_root(factory_copy):
    mutate_yaml(
        factory_copy / "factory.yaml",
        lambda d: stages(d)["triage"].update(prompt={"file": "../secrets.md"}),
    )
    assert "bp.prompt-file-outside-root" in codes(factory_copy)


def test_prompt_file_absolute_path(factory_copy):
    mutate_yaml(
        factory_copy / "factory.yaml",
        lambda d: stages(d)["triage"].update(prompt={"file": "C:/Windows/win.ini"}),
    )
    assert "bp.prompt-file-outside-root" in codes(factory_copy)


def test_foreman_cannot_be_staffed_in_nested_scope(factory_copy):
    def add_nested(d):
        stages(d)["implement"] = {
            "worker": "implementer",
            "start": {"to": "code"},
            "stages": {"code": {"worker": "foreman", "prompt": "x", "to": "end"}},
            "to": "review",
        }

    mutate_yaml(factory_copy / "factory.yaml", add_nested)
    assert "bp.foreman-in-nested-scope" in codes(factory_copy)


def test_worker_containment_self_cycle(factory_copy):
    # implementer 가 담당하는 scope 안에 다시 implementer 가 담당하는 scope
    def add_nested(d):
        stages(d)["implement"] = {
            "worker": "implementer",
            "start": {"to": "inner"},
            "stages": {
                "inner": {
                    "worker": "implementer",
                    "start": {"to": "leaf"},
                    "stages": {"leaf": {"worker": "implementer", "prompt": "x", "to": "end"}},
                    "to": "end",
                }
            },
            "to": "review",
        }

    mutate_yaml(factory_copy / "factory.yaml", add_nested)
    assert "bp.worker-containment-cycle" in codes(factory_copy)


def test_worker_containment_indirect_cycle(factory_copy):
    # implementer -> reviewer -> implementer
    def add_nested(d):
        stages(d)["implement"] = {
            "worker": "implementer",
            "start": {"to": "a"},
            "stages": {
                "a": {
                    "worker": "reviewer",
                    "start": {"to": "b"},
                    "stages": {
                        "b": {
                            "worker": "implementer",
                            "start": {"to": "leaf"},
                            "stages": {"leaf": {"worker": "implementer", "prompt": "x", "to": "end"}},
                            "to": "end",
                        }
                    },
                    "to": "end",
                }
            },
            "to": "review",
        }

    mutate_yaml(factory_copy / "factory.yaml", add_nested)
    cycle = next(d for d in diags(factory_copy) if d.code == "bp.worker-containment-cycle")
    assert "implementer" in cycle.message and "reviewer" in cycle.message


def test_shared_blueprint_is_not_resolved(factory_copy):
    def use_shared(d):
        d["blueprint"] = {"extends": "warp/core@^1"}

    mutate_yaml(factory_copy / "factory.yaml", use_shared)
    found = diags(factory_copy)
    assert any(d.code == "inv.shared-unresolved" and d.pointer == "/blueprint/extends" for d in found)
    # blueprint 가 불완전하므로 stage 참조는 오류가 아니라 '확인 불가' 경고가 된다.
    assert "inv.stage-unverified" in [d.code for d in found]
    assert "inv.stage-unknown" not in [d.code for d in found]
