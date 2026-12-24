"""검증 파이프라인: 로드 -> 파일 단위 스키마 -> 크로스파일 불변식."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .diagnostics import Diagnostic
from .invariants import check_invariants
from .loader import FactoryTree, load_factory
from .schema_validate import validate_schemas


@dataclass
class ValidationResult:
    tree: FactoryTree
    diagnostics: list[Diagnostic]

    def count(self, severity: str) -> int:
        return sum(1 for d in self.diagnostics if d.severity == severity)

    @property
    def ok(self) -> bool:
        return self.count("error") == 0


def validate_factory(root: str | Path) -> ValidationResult:
    tree = load_factory(root)
    diagnostics = [*tree.diagnostics, *validate_schemas(tree)]
    # 읽지 못한 파일은 트리에서 빠진다. 그 상태로 파일 간 검사를 하면
    # "blueprint 없음" 같은 거짓 오류가 연쇄로 생기므로 검사를 건너뛰고 알린다.
    failed = sorted({d.file for d in tree.diagnostics if d.severity == "error" and d.code.startswith("parse.")})
    if failed:
        diagnostics.append(
            Diagnostic(
                "info",
                "inv.skipped-parse-errors",
                f"파싱에 실패한 파일이 있어 파일 간 검사(invariants, blueprint)를 건너뜁니다: {', '.join(map(str, failed))}",
                spec="ext",
            )
        )
    else:
        diagnostics.extend(check_invariants(tree))
    diagnostics.sort(key=lambda d: d.sort_key())
    return ValidationResult(tree, diagnostics)
