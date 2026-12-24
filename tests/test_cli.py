"""CLI 동작과 종료 코드 테스트."""

from __future__ import annotations

import json

from helpers import mutate_md

from sglab.cli import main


def run(capsys, *argv):
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_valid_factory_exits_zero(capsys, memo_app):
    code, out, _ = run(capsys, "validate", str(memo_app))
    assert code == 0
    assert "오류 0, 경고 0" in out


def test_errors_exit_one(capsys, factory_copy):
    (factory_copy / "stages" / "review.md").unlink()
    code, out, _ = run(capsys, "validate", str(factory_copy))
    assert code == 1
    assert "bp.prompt-file-missing" in out


def test_missing_directory_exits_two(capsys, tmp_path):
    code, _, err = run(capsys, "validate", str(tmp_path / "nope"))
    assert code == 2
    assert "검증하지 못했습니다" in err


def test_json_output_is_machine_readable(capsys, factory_copy):
    (factory_copy / "stages" / "review.md").unlink()
    code, out, _ = run(capsys, "validate", str(factory_copy), "--format", "json")
    payload = json.loads(out)
    assert code == 1
    assert payload["summary"]["errors"] == 1
    assert payload["diagnostics"][0]["code"] == "bp.prompt-file-missing"


def test_warnings_pass_unless_strict(capsys, factory_copy):
    mutate_md(
        factory_copy / "workers" / "triager" / "worker.md",
        lambda d: d.update(extends="warp/core/task-worker@^1"),
    )
    code, out, _ = run(capsys, "validate", str(factory_copy))
    assert code == 0 and "inv.shared-unresolved" in out
    code, _, _ = run(capsys, "validate", str(factory_copy), "--strict")
    assert code == 1


def test_info_is_hidden_without_verbose(capsys, factory_copy):
    from helpers import mutate_yaml

    mutate_yaml(
        factory_copy / "factory.yaml",
        lambda d: d["blueprint"]["stages"].update(orphan={"worker": "reviewer", "prompt": "x", "to": "end"}),
    )
    _, quiet, _ = run(capsys, "validate", str(factory_copy))
    _, loud, _ = run(capsys, "validate", str(factory_copy), "-v")
    assert "bp.stage-disconnected" not in quiet and "정보 1건은 -v" in quiet
    assert "bp.stage-disconnected" in loud
