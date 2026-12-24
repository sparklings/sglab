"""SPEC §5 크로스파일 불변식 테스트. 각 테스트는 정상 샘플에 결함 하나만 넣는다."""

from __future__ import annotations

import shutil

from helpers import codes, diags, mutate_md, mutate_yaml


def test_baseline_has_no_diagnostics(memo_app):
    assert diags(memo_app) == []


# ---------------------------------------------------------------- §5.1 Factory
def test_forge_required_when_multiple_forges(factory_copy):
    mutate_yaml(factory_copy / "factory.yaml", lambda d: d["codeForges"].append("gitlab"))
    assert "inv.forge-ambiguous" in codes(factory_copy)


def test_required_repo_must_be_declared(factory_copy):
    mutate_md(
        factory_copy / "workers" / "implementer" / "worker.md",
        lambda d: d.update(requiredRepos=[{"owner": "someone", "name": "else"}]),
    )
    assert "inv.required-repo-undeclared" in codes(factory_copy)


def test_required_repo_declared_is_ok(factory_copy):
    mutate_md(
        factory_copy / "workers" / "implementer" / "worker.md",
        lambda d: d.update(requiredRepos=[{"owner": "sglab-learning", "name": "memo-app"}]),
    )
    assert codes(factory_copy) == []


def test_required_repo_ambiguous_across_forges(factory_copy):
    def two_forges(d):
        d["codeForges"] = ["github", "gitlab"]
        d["repositories"] = [
            {"owner": "sglab-learning", "name": "memo-app", "codeForge": "github"},
            {"owner": "sglab-learning", "name": "memo-app", "codeForge": "gitlab"},
        ]

    mutate_yaml(factory_copy / "factory.yaml", two_forges)
    mutate_md(
        factory_copy / "workers" / "implementer" / "worker.md",
        lambda d: d.update(requiredRepos=[{"owner": "sglab-learning", "name": "memo-app"}]),
    )
    assert "inv.required-repo-ambiguous" in codes(factory_copy)


def test_automation_required_repo_is_checked_too(factory_copy):
    mutate_md(
        factory_copy / "automations" / "ready-issue-intake" / "automation.md",
        lambda d: d.update(requiredRepos=[{"owner": "x", "name": "y"}]),
    )
    assert "inv.required-repo-undeclared" in codes(factory_copy)


# ---------------------------------------------------------------- §5.2 Workers
def test_two_foremen_is_an_error(factory_copy):
    mutate_md(factory_copy / "workers" / "triager" / "worker.md", lambda d: d.update(workerRole="foreman"))
    assert "inv.foreman-count" in codes(factory_copy, "error")


def test_no_foreman_is_an_error_without_shared_components(factory_copy):
    mutate_md(factory_copy / "workers" / "foreman" / "worker.md", lambda d: d.update(workerRole="custom"))
    assert "inv.foreman-count" in codes(factory_copy, "error")


def test_no_foreman_only_warns_when_shared_components_may_supply_one(factory_copy):
    mutate_md(factory_copy / "workers" / "foreman" / "worker.md", lambda d: d.update(workerRole="custom"))
    (factory_copy / "imports").mkdir()
    (factory_copy / "imports" / "acme.yaml").write_text("source: acme/shared\n", encoding="utf-8")
    assert "inv.foreman-count" not in codes(factory_copy)
    assert "inv.foreman-unverified" in codes(factory_copy, "warning")


def test_spawnable_by_is_forbidden_with_blueprint(factory_copy):
    mutate_md(factory_copy / "workers" / "triager" / "worker.md", lambda d: d.update(spawnableBy=["foreman"]))
    assert "inv.spawnable-with-blueprint" in codes(factory_copy)


def test_spawnable_by_must_name_existing_workers(factory_copy):
    def drop_blueprint(d):
        del d["blueprint"]

    mutate_yaml(factory_copy / "factory.yaml", drop_blueprint)
    mutate_md(factory_copy / "workers" / "triager" / "worker.md", lambda d: d.update(spawnableBy=["ghost"]))
    assert "inv.spawnable-unknown" in codes(factory_copy)


def test_worker_runner_must_exist(factory_copy):
    mutate_md(factory_copy / "workers" / "triager" / "worker.md", lambda d: d.update(runner="nope"))
    found = [d for d in diags(factory_copy) if d.code == "inv.ref-unknown"]
    assert found and found[0].file == "workers/triager/worker.md"


def test_default_runner_must_exist(factory_copy):
    mutate_yaml(factory_copy / "factory.yaml", lambda d: d["workerDefaults"].update(runner="nope"))
    assert "inv.ref-unknown" in codes(factory_copy)


# ------------------------------------------------------------ §4.1 공유 컴포넌트
def test_import_alias_warp_is_reserved(factory_copy):
    (factory_copy / "imports").mkdir()
    (factory_copy / "imports" / "warp.yaml").write_text("source: acme/shared\n", encoding="utf-8")
    assert "inv.import-alias-reserved" in codes(factory_copy)


def test_extends_with_undeclared_alias(factory_copy):
    mutate_md(factory_copy / "workers" / "triager" / "worker.md", lambda d: d.update(extends="acme/task-worker"))
    assert "inv.import-alias-undefined" in codes(factory_copy, "error")


def test_extends_with_declared_alias_is_reported_as_unresolved(factory_copy):
    (factory_copy / "imports").mkdir()
    (factory_copy / "imports" / "acme.yaml").write_text("source: acme/shared\n", encoding="utf-8")
    mutate_md(factory_copy / "workers" / "triager" / "worker.md", lambda d: d.update(extends="acme/task-worker"))
    found = diags(factory_copy)
    assert not [d for d in found if d.severity == "error"]
    assert any(d.code == "inv.shared-unresolved" for d in found)


def test_warp_hosted_ref_is_reported_as_unresolved(factory_copy):
    mutate_md(
        factory_copy / "workers" / "triager" / "worker.md",
        lambda d: d.update(extends="warp/core/task-worker@^1"),
    )
    assert "inv.shared-unresolved" in codes(factory_copy, "warning")


# ------------------------------------------------------------ §5.4 Automations
def test_automation_worker_must_exist(factory_copy):
    mutate_md(factory_copy / "automations" / "ready-issue-intake" / "automation.md", lambda d: d.update(worker="ghost"))
    assert "inv.ref-unknown" in codes(factory_copy)


def test_automation_stage_must_exist(factory_copy):
    mutate_md(factory_copy / "automations" / "weekly-review-sweep" / "automation.md", lambda d: d.update(stage="nowhere"))
    assert "inv.stage-unknown" in codes(factory_copy)


def test_automation_stage_requires_blueprint(factory_copy):
    def drop_blueprint(d):
        del d["blueprint"]

    mutate_yaml(factory_copy / "factory.yaml", drop_blueprint)
    assert "inv.stage-requires-blueprint" in codes(factory_copy)


def test_only_one_inline_schedule_may_omit_name(factory_copy):
    def two_unnamed(d):
        d["triggers"] = [
            {"provider": "schedule", "event": "cron_fired", "schedule": {"cron": "0 0 * * 1"}},
            {"provider": "schedule", "event": "cron_fired", "schedule": {"cron": "0 0 * * 2"}},
        ]

    mutate_md(factory_copy / "automations" / "weekly-review-sweep" / "automation.md", two_unnamed)
    assert "inv.schedule-name-missing" in codes(factory_copy)


def test_one_unnamed_schedule_is_fine(factory_copy):
    def one_unnamed(d):
        d["triggers"] = [{"provider": "schedule", "event": "cron_fired", "schedule": {"cron": "0 0 * * 1"}}]

    mutate_md(factory_copy / "automations" / "weekly-review-sweep" / "automation.md", one_unnamed)
    assert codes(factory_copy) == []


# --------------------------------------------------------------- §5.6 Webhooks
def test_webhook_delivery_header_cannot_be_credential(factory_copy):
    mutate_yaml(factory_copy / "webhooks" / "ci-status.yaml", lambda d: d.update(deliveryIdHeader="Authorization"))
    assert "inv.webhook-header-credential" in codes(factory_copy)


def test_webhook_delivery_header_must_be_valid_name(factory_copy):
    mutate_yaml(factory_copy / "webhooks" / "ci-status.yaml", lambda d: d.update(deliveryIdHeader="bad header"))
    assert "inv.webhook-header-invalid" in codes(factory_copy)


# ---------------------------------------------------------------- §5.7 Scorers
def scorer_path(root):
    return root / "scorers" / "implementation-quality" / "scorer.md"


def test_scorer_body_is_required(factory_copy):
    mutate_md(scorer_path(factory_copy), lambda d: None, body="\n  \n")
    assert "inv.scorer-body-empty" in codes(factory_copy)


def test_scorer_name_must_be_unique(factory_copy):
    shutil.copytree(scorer_path(factory_copy).parent, factory_copy / "scorers" / "copy")
    assert "inv.scorer-name-duplicate" in codes(factory_copy)


def test_scorer_label_values_must_be_unique(factory_copy):
    def dup(d):
        d["labels"][1]["value"] = d["labels"][0]["value"]

    mutate_md(scorer_path(factory_copy), dup)
    assert "inv.scorer-label-duplicate" in codes(factory_copy)


def test_scorer_needs_a_passing_label(factory_copy):
    def raise_bar(d):
        d["passingScore"] = 1.0
        d["labels"][0]["score"] = 0.9

    mutate_md(scorer_path(factory_copy), raise_bar)
    assert "inv.scorer-no-passing-label" in codes(factory_copy)


def test_scorer_needs_a_failing_label(factory_copy):
    mutate_md(scorer_path(factory_copy), lambda d: d.update(passingScore=0.0))
    assert "inv.scorer-no-failing-label" in codes(factory_copy)


def test_scorer_stage_must_exist(factory_copy):
    mutate_md(scorer_path(factory_copy), lambda d: d.update(stages=["ghost"]))
    assert "inv.stage-unknown" in codes(factory_copy)


def test_scorer_worker_must_exist(factory_copy):
    def by_worker(d):
        del d["stages"]
        d["workers"] = ["ghost"]

    mutate_md(scorer_path(factory_copy), by_worker)
    assert "inv.ref-unknown" in codes(factory_copy)


# ------------------------------------------------------------- §5.8 Benchmarks
def suite_dir(root):
    return root / "benchmarks" / "implementation-bench"


def test_suite_task_must_have_a_file(factory_copy):
    mutate_yaml(suite_dir(factory_copy) / "suite.yaml", lambda d: d["tasks"].append("ghost-task"))
    assert "inv.suite-task-missing-file" in codes(factory_copy)


def test_task_file_must_be_listed_exactly_once(factory_copy):
    shutil.copy(suite_dir(factory_copy) / "tasks" / "add-memo-search.yaml", suite_dir(factory_copy) / "tasks" / "extra.yaml")
    assert "inv.suite-task-unlisted" in codes(factory_copy)


def test_suite_config_worker_must_exist(factory_copy):
    def bad(d):
        d["configurations"][0]["workers"][0]["worker"] = "ghost"

    mutate_yaml(suite_dir(factory_copy) / "suite.yaml", bad)
    assert "inv.suite-config-worker-unknown" in codes(factory_copy)


def test_suite_config_names_must_be_unique(factory_copy):
    def bad(d):
        d["configurations"][1]["name"] = d["configurations"][0]["name"]

    mutate_yaml(suite_dir(factory_copy) / "suite.yaml", bad)
    assert "inv.suite-config-name-duplicate" in codes(factory_copy)


def test_suite_name_must_be_unique(factory_copy):
    shutil.copytree(suite_dir(factory_copy), factory_copy / "benchmarks" / "copy")
    assert "inv.suite-name-duplicate" in codes(factory_copy)


def test_suite_stage_must_exist(factory_copy):
    def bad(d):
        d["stage"] = "ghost"

    mutate_yaml(suite_dir(factory_copy) / "suite.yaml", bad)
    assert "inv.stage-unknown" in codes(factory_copy)
