"""파싱 실패가 만드는 연쇄(거짓) 오류를 막는다.

파일을 읽지 못하면 그 파일을 전제로 한 파일 간 검사는 판단할 수 없으므로 건너뛴다.
"""

from __future__ import annotations

from pathlib import Path

from helpers import codes, diags, edit_text


def _break_factory_yaml(root: Path) -> None:
    # 최상위 키를 하나 더 써서 중복 키를 만든다.
    edit_text(root / "factory.yaml", "schemaVersion:", "schemaVersion: \"0.2.0\"\nschemaVersion:")


def test_factory_parse_failure_reports_only_parse_error(factory_copy: Path):
    _break_factory_yaml(factory_copy)
    errors = codes(factory_copy, "error")
    assert errors == ["parse.duplicate-key"], errors


def test_worker_parse_failure_does_not_cascade(factory_copy: Path):
    path = factory_copy / "workers" / "foreman" / "worker.md"
    path.write_text("---\nname: x\n", encoding="utf-8")  # 닫는 펜스 없음
    errors = codes(factory_copy, "error")
    assert "parse.frontmatter-close" in errors
    assert not [c for c in errors if c.startswith("inv.") or c.startswith("bp.")], errors


def test_skipped_cross_file_checks_are_disclosed(factory_copy: Path):
    _break_factory_yaml(factory_copy)
    infos = [d for d in diags(factory_copy) if d.severity == "info"]
    assert any(d.code == "inv.skipped-parse-errors" for d in infos)


def test_duplicate_key_message_is_clean(factory_copy: Path):
    _break_factory_yaml(factory_copy)
    msg = next(d.message for d in diags(factory_copy) if d.code == "parse.duplicate-key")
    assert "unicode string" not in msg
    assert "schemaVersion" in msg
    assert len(msg) < 150
