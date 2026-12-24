"""tests/fixtures/broken/* 가 의도한 진단 코드를 정말로 내는지 확인한다.

예제는 `tools/materialize_broken.py` 로 만든다. 샘플이나 검증기가 바뀌어 약속이 깨지면 여기서 드러난다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from sglab.validate import validate_factory

BROKEN = Path(__file__).resolve().parent / "fixtures" / "broken"
CASES = sorted(p for p in BROKEN.iterdir() if (p / "EXPECT.txt").is_file()) if BROKEN.is_dir() else []


def test_broken_examples_exist():
    assert len(CASES) >= 10, "python tools/materialize_broken.py 를 먼저 실행하세요"


@pytest.mark.parametrize("case", CASES, ids=lambda p: p.name)
def test_case_reports_expected_code(case: Path):
    expected = (case / "EXPECT.txt").read_text(encoding="utf-8").splitlines()[0]
    result = validate_factory(case)
    found = {d.code for d in result.diagnostics if d.severity == "error"}
    assert expected in found, f"{case.name}: 기대 {expected}, 실제 {sorted(found)}"
    assert not result.ok
