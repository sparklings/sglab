"""결과물(프로젝트) 관리(D69). 결과물은 `workspace/<이름>/` 폴더 하나이고 각자 git 저장소·릴리즈를 가진다.

이름은 소문자·숫자·`-`·`_` 만 쓰고(최대 40자) 폴더 밖으로 나가지 못한다. 에이전트의 작업 폴더는 이 폴더 하나로 좁혀진다(D29 보다 엄격).
선택한 결과물은 기록 폴더의 `.project` 파일에 남긴다(서버를 다시 켜도 유지).
"""

from __future__ import annotations

import re
from pathlib import Path

from .deliverable import GitError, dirty_files, tags
from .release import latest_version

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
CURRENT_FILE = ".project"


class ProjectError(Exception):
    pass


def valid_name(name: str) -> bool:
    return NAME.fullmatch(name) is not None


def is_deliverable(folder: Path) -> bool:
    """폴더 자체가 결과물(옛 단일 작업 폴더 방식)인가. git 저장소이거나 진입 파일이 있으면 그렇다."""
    return (folder / ".git").exists() or (folder / "app.py").is_file()


def list_projects(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir() and valid_name(p.name))


def project_dir(root: Path, name: str) -> Path:
    """이름의 결과물 폴더(있어야 한다). 이름이 규칙에 어긋나거나 root 밖이면 거부한다."""
    if not valid_name(name):
        raise ProjectError("결과물 이름은 소문자·숫자·-·_ 만 쓰고 40자 이하여야 합니다(예: blog).")
    path = (root / name).resolve()
    if path.parent != root.resolve() or path.is_symlink():
        raise ProjectError("결과물 폴더가 안전하지 않습니다.")
    if not path.is_dir():
        raise ProjectError(f"그런 결과물이 없습니다: {name}")
    return path


def create(root: Path, name: str) -> Path:
    if not valid_name(name):
        raise ProjectError("결과물 이름은 소문자·숫자·-·_ 만 쓰고 40자 이하여야 합니다(예: blog).")
    path = (root / name).resolve()
    if path.parent != root.resolve():
        raise ProjectError("결과물 폴더가 안전하지 않습니다.")
    if path.exists():
        raise ProjectError(f"이미 있는 결과물입니다: {name}")
    path.mkdir(parents=True)
    return path


def info(root: Path, name: str) -> dict:
    """화면용: 최신 릴리즈와 이전 실행이 남긴 커밋되지 않은 변경 수."""
    wd = root / name
    try:
        release = latest_version([t for t in tags(wd) if not t.startswith(("canceled/", "run/"))]) if (wd / ".git").exists() else None
    except (GitError, OSError):
        release = None
    try:
        leftovers = len(dirty_files(wd)) if (wd / ".git").exists() else 0
    except (GitError, OSError):
        leftovers = 0
    return {"name": name, "release": release, "leftovers": leftovers}


def read_current(log_dir: Path) -> str | None:
    try:
        name = (log_dir / CURRENT_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return name if valid_name(name) else None


def write_current(log_dir: Path, name: str) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / CURRENT_FILE).write_text(name + "\n", encoding="utf-8", newline="\n")
