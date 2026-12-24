"""테스트용 도구: 샘플 팩토리를 구조적으로 망가뜨린다."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

from sglab.parse import parse_markdown
from sglab.validate import validate_factory

_yaml = YAML()  # round-trip: 주석과 순서를 보존
_yaml.default_flow_style = False
_yaml.allow_unicode = True
_yaml.width = 4096


def mutate_yaml(path: Path, fn: Callable[[Any], None]) -> None:
    """YAML 파일을 읽어 `fn(data)` 로 고친 뒤 다시 쓴다."""
    with path.open(encoding="utf-8") as f:
        data = _yaml.load(f)
    fn(data)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        _yaml.dump(data, f)


def mutate_md(path: Path, fn: Callable[[Any], None], body: str | None = None) -> None:
    """frontmatter 를 고친다. body 를 주면 본문도 교체한다."""
    doc = parse_markdown(path.read_text(encoding="utf-8"))
    with path.open(encoding="utf-8") as f:
        text = f.read()
    # frontmatter 만 round-trip 으로 다시 읽어 주석을 보존한다.
    inner = text.split("---\n", 2)[1]
    data = _yaml.load(inner) or {}
    fn(data)
    from io import StringIO

    buf = StringIO()
    _yaml.dump(data, buf)
    new_body = doc.body if body is None else body
    path.write_text(f"---\n{buf.getvalue()}---\n{new_body}", encoding="utf-8", newline="\n")


def edit_text(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{path.name} 에 {old!r} 이(가) 없습니다"
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def diags(root: Path):
    return validate_factory(root).diagnostics


def codes(root: Path, severity: str | None = None) -> list[str]:
    return [d.code for d in diags(root) if severity is None or d.severity == severity]
