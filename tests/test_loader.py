"""SPEC §2 디렉터리 구조 발견 규칙 테스트."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sglab.loader import load_factory


def names(tree, kind):
    return sorted(r.name for r in tree.of_kind(kind))


def codes(tree):
    return {d.code for d in tree.diagnostics}


def test_memo_app_is_discovered(memo_app):
    tree = load_factory(memo_app)
    assert tree.diagnostics == []
    assert tree.factory is not None and tree.factory.data["name"] == "memo-app-factory"
    assert names(tree, "worker") == ["foreman", "implementer", "reviewer", "spec-writer", "triager"]
    assert names(tree, "automation") == ["ready-issue-intake", "weekly-review-sweep"]
    assert names(tree, "runner") == ["windows-local"]
    assert names(tree, "webhook") == ["ci-status"]
    assert names(tree, "scorer") == ["implementation-quality"]
    assert names(tree, "benchmark-suite") == ["implementation-bench"]
    assert names(tree, "benchmark-task") == ["implementation-bench/add-memo-search"]
    assert names(tree, "skill") == ["skills/flask-sqlite-testing"]


def test_identity_comes_from_path_not_fields(factory_copy):
    # SPEC §2: 워커 이름은 디렉터리 이름이다. frontmatter 안의 어떤 필드도 이름이 아니다.
    tree = load_factory(factory_copy)
    worker = next(r for r in tree.of_kind("worker") if r.name == "triager")
    assert "name" not in worker.data
    assert worker.path == "workers/triager/worker.md"


def test_markdown_body_is_kept(memo_app):
    tree = load_factory(memo_app)
    scorer = tree.of_kind("scorer")[0]
    assert scorer.body is not None and "채점 기준" in scorer.body


def test_missing_factory_yaml(tmp_path):
    tree = load_factory(tmp_path)
    assert "layout.missing-factory-yaml" in codes(tree)


def test_not_a_directory_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_factory(tmp_path / "nope")


def test_parse_error_becomes_diagnostic_and_continues(factory_copy):
    bad = factory_copy / "workers" / "triager" / "worker.md"
    bad.write_text("description: no fence\n", encoding="utf-8")
    tree = load_factory(factory_copy)
    diag = next(d for d in tree.diagnostics if d.code == "parse.frontmatter-open")
    assert diag.file == "workers/triager/worker.md"
    # 나머지 워커는 계속 읽힌다
    assert "foreman" in names(tree, "worker")
    assert "triager" not in names(tree, "worker")


def test_duplicate_key_in_factory_yaml(factory_copy):
    path = factory_copy / "factory.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\nname: dup\n", encoding="utf-8")
    tree = load_factory(factory_copy)
    assert "parse.duplicate-key" in codes(tree)
    assert tree.factory is None


def test_non_utf8_file(factory_copy):
    (factory_copy / "runners" / "windows-local.yaml").write_bytes("한글".encode("cp949"))
    tree = load_factory(factory_copy)
    assert "parse.encoding" in codes(tree)


def test_worker_dir_without_worker_md_warns(factory_copy):
    (factory_copy / "workers" / "empty").mkdir()
    tree = load_factory(factory_copy)
    assert "layout.missing-file" in codes(tree)


def test_direct_import_override_path(factory_copy):
    override = factory_copy / "workers" / "@acme" / "task-worker"
    override.mkdir(parents=True)
    (override / "worker.md").write_text("---\n---\nbody", encoding="utf-8")
    tree = load_factory(factory_copy)
    assert "@acme/task-worker" in names(tree, "worker")


def test_yml_in_runners_is_flagged_but_allowed_in_imports(factory_copy):
    (factory_copy / "runners" / "extra.yml").write_text("description: x\n", encoding="utf-8")
    (factory_copy / "imports").mkdir()
    (factory_copy / "imports" / "acme.yml").write_text("source: acme/shared\n", encoding="utf-8")
    tree = load_factory(factory_copy)
    assert "layout.unexpected-file" in codes(tree)  # runners/*.yml
    assert names(tree, "import") == ["acme"]


@pytest.mark.skipif(os.name == "nt", reason="Windows 에서는 심볼릭 링크 생성에 권한이 필요할 수 있다")
def test_symlinks_are_not_followed(factory_copy: Path):
    (factory_copy / "workers" / "linked").symlink_to(factory_copy / "workers" / "triager")
    tree = load_factory(factory_copy)
    assert "layout.symlink-skipped" in codes(tree)
    assert "linked" not in names(tree, "worker")


def test_routers_directory_is_reported(factory_copy):
    (factory_copy / "routers").mkdir()
    tree = load_factory(factory_copy)
    assert "layout.routers-unsupported" in codes(tree)
