"""파일 단위 JSON Schema 검증 테스트."""

from __future__ import annotations

from sglab.loader import load_factory
from sglab.schema_validate import validate_schemas


def schema_codes(root):
    return [(d.file, d.pointer, d.code) for d in validate_schemas(load_factory(root))]


def test_memo_app_passes_all_schemas(memo_app):
    assert validate_schemas(load_factory(memo_app)) == []


def test_unknown_key_is_rejected_with_hint(factory_copy):
    path = factory_copy / "workers" / "triager" / "worker.md"
    path.write_text("---\nworkerRole: triage\nbogus: 1\n---\nbody", encoding="utf-8")
    diags = validate_schemas(load_factory(factory_copy))
    diag = next(d for d in diags if d.code == "schema.additionalProperties")
    assert diag.file == "workers/triager/worker.md"
    assert "x-" in diag.message


def test_extension_keys_with_x_prefix_are_allowed(factory_copy):
    path = factory_copy / "workers" / "triager" / "worker.md"
    path.write_text("---\nworkerRole: triage\nx-sglab:\n  note: ok\n---\nbody", encoding="utf-8")
    assert validate_schemas(load_factory(factory_copy)) == []


def test_model_and_harness_are_mutually_exclusive(factory_copy):
    path = factory_copy / "workers" / "triager" / "worker.md"
    path.write_text(
        "---\nmodel: claude-sonnet-5-5\nharness:\n  type: claude-code\n  model: claude-opus-5-5\n---\nbody",
        encoding="utf-8",
    )
    assert any(d.file == "workers/triager/worker.md" for d in validate_schemas(load_factory(factory_copy)))


def test_wrong_schema_version(factory_copy):
    path = factory_copy / "factory.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace('"0.2.0"', '"0.1"'), encoding="utf-8")
    diags = validate_schemas(load_factory(factory_copy))
    assert any(d.file == "factory.yaml" and d.pointer == "/schemaVersion" for d in diags)


def test_invalid_worker_role(factory_copy):
    path = factory_copy / "workers" / "triager" / "worker.md"
    path.write_text("---\nworkerRole: boss\n---\nbody", encoding="utf-8")
    diags = validate_schemas(load_factory(factory_copy))
    assert any(d.code == "schema.enum" and d.pointer == "/workerRole" for d in diags)


def test_linux_runner_requires_docker_image(factory_copy):
    (factory_copy / "runners" / "windows-local.yaml").write_text("platform:\n  os: linux\n", encoding="utf-8")
    diags = validate_schemas(load_factory(factory_copy))
    assert any(d.file == "runners/windows-local.yaml" for d in diags)


def test_signature_webhook_requires_scheme(factory_copy):
    (factory_copy / "webhooks" / "ci-status.yaml").write_text(
        "authMode: signature\nsecretName: CI_WEBHOOK_SECRET\n", encoding="utf-8"
    )
    diags = validate_schemas(load_factory(factory_copy))
    assert any(d.file == "webhooks/ci-status.yaml" for d in diags)


def test_schedule_trigger_requires_cron(factory_copy):
    path = factory_copy / "automations" / "weekly-review-sweep" / "automation.md"
    path.write_text(
        "---\nstage: review\ntriggers:\n  - provider: schedule\n    event: cron_fired\n---\nbody", encoding="utf-8"
    )
    diags = validate_schemas(load_factory(factory_copy))
    assert any(d.file.endswith("weekly-review-sweep/automation.md") for d in diags)


def test_stage_automation_cannot_override_model(factory_copy):
    path = factory_copy / "automations" / "weekly-review-sweep" / "automation.md"
    text = path.read_text(encoding="utf-8").replace("stage: review\n", "stage: review\nmodel: claude-opus-5-5\n")
    path.write_text(text, encoding="utf-8")
    diags = validate_schemas(load_factory(factory_copy))
    assert any(d.file.endswith("weekly-review-sweep/automation.md") for d in diags)


def test_blueprint_leaf_needs_exactly_one_of_prompt_or_scope(factory_copy):
    path = factory_copy / "factory.yaml"
    text = path.read_text(encoding="utf-8").replace(
        "      prompt: 결과를 요청자에게 요약해서 알리고, 변경된 파일 목록을 첨부한다.\n", ""
    )
    path.write_text(text, encoding="utf-8")
    diags = validate_schemas(load_factory(factory_copy))
    assert any(d.file == "factory.yaml" and "/blueprint/stages/handoff" in d.pointer for d in diags)


def test_reserved_stage_name(factory_copy):
    path = factory_copy / "factory.yaml"
    text = path.read_text(encoding="utf-8").replace("    handoff:\n", "    end:\n").replace("stage: handoff", "stage: end")
    path.write_text(text, encoding="utf-8")
    diags = validate_schemas(load_factory(factory_copy))
    assert any(d.file == "factory.yaml" for d in diags)
