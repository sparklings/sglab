"""공용 픽스처."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path_factory, monkeypatch):
    """개발자 PC 의 실제 `.sglab/settings.json` 이 테스트에 섞이지 않게 한다(D52)."""
    monkeypatch.setenv("SGLAB_SETTINGS", str(tmp_path_factory.mktemp("settings") / "settings.json"))


@pytest.fixture
def memo_app() -> Path:
    """정상 샘플 팩토리(읽기 전용으로만 쓴다)."""
    return TEMPLATES / "memo-app"


@pytest.fixture
def factory_copy(tmp_path: Path, memo_app: Path) -> Path:
    """샘플 팩토리를 임시 폴더로 복사한다. 테스트가 마음대로 망가뜨려도 된다."""
    target = tmp_path / "factory"
    shutil.copytree(memo_app, target)
    return target
