"""산출물(작업 폴더)을 git 저장소로 다룬다. docs/decisions.md D36.

에이전트가 아니라 sglab 이 git 을 부른다(에이전트에게 git 권한은 없다). 실행마다 변경을 커밋하고 `run/<기록 id>` 태그를
붙여 "요청 → 버전"을 추적한다. 커밋 작성자는 `sglab` 으로 고정한다(사용자 git 설정과 무관).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

_IDENT = ["-c", "user.name=sglab", "-c", "user.email=sglab@localhost", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"]
GITIGNORE = ".venv/\n__pycache__/\n*.pyc\n.pytest_cache/\n*.egg-info/\ndist/\nbuild/\n*.db\n"


class GitError(RuntimeError):
    """git 이 없거나 명령이 실패했다. 실행 자체는 막지 않고 호출 쪽이 경고로 다룬다."""


def git(wd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    if shutil.which("git") is None:
        raise GitError("git 을 찾을 수 없습니다.")
    p = subprocess.run(["git", *_IDENT, *args], cwd=wd, capture_output=True, text=True, encoding="utf-8")
    if check and p.returncode != 0:
        raise GitError(f"git {' '.join(args)} 실패: {(p.stderr or p.stdout).strip()}")
    return p


def ensure_repo(wd: Path) -> None:
    """작업 폴더를 만들고 git 저장소가 아니면 초기화한다. `.gitignore` 는 없을 때만 쓴다."""
    wd.mkdir(parents=True, exist_ok=True)
    if shutil.which("git") is None:
        raise GitError("git 을 찾을 수 없습니다.")
    if not (wd / ".git").exists():
        git(wd, "init", "-q")
    ignore = wd / ".gitignore"
    if not ignore.exists():
        ignore.write_text(GITIGNORE, encoding="utf-8", newline="\n")


def head(wd: Path) -> str | None:
    p = git(wd, "rev-parse", "--verify", "-q", "HEAD", check=False)
    return p.stdout.strip() or None if p.returncode == 0 else None


def tags(wd: Path, prefix: str = "") -> list[str]:
    return sorted(t for t in git(wd, "tag", "--list").stdout.split() if t.startswith(prefix))


def dirty_files(wd: Path) -> list[str]:
    """커밋되지 않은 변경(추적 안 된 파일 포함)의 경로들. 아직 커밋이 없는 새 결과물이면 빈 목록(처음부터 다 새 파일이다)."""
    if head(wd) is None:
        return []
    out = git(wd, "status", "--porcelain", "-uall").stdout.splitlines()
    return [ln[3:].strip().strip('"') for ln in out if len(ln) > 3]


def commit_all(wd: Path, message: str) -> int | None:
    """바뀐 파일을 모두 커밋한다. 바뀐 것이 없으면 None, 있으면 바뀐 파일 수."""
    git(wd, "add", "-A")
    changed = [ln for ln in git(wd, "diff", "--cached", "--name-only").stdout.splitlines() if ln]
    if not changed:
        return None
    git(wd, "commit", "-q", "-m", message)
    return len(changed)


def snapshot(wd: Path, run_id: str, request: str) -> dict:
    """실행 하나의 결과를 커밋하고 `run/<id>` 태그를 붙인다. 같은 id 로 다시 부르면 태그를 옮긴다(이어하기)."""
    base = head(wd)
    first_line = (request.strip().splitlines() or [""])[0][:72]
    changed = commit_all(wd, f"run {run_id}: {first_line}")
    commit = head(wd)
    tag = None
    if commit is not None:
        tag = f"run/{run_id}"
        git(wd, "tag", "-f", tag, commit)
    return {"base": base, "commit": commit, "tag": tag, "changedFiles": changed or 0}
