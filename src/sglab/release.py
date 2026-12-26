"""release stage: 결과물 git 저장소에 버전 태그와 변경 이력, 아카이브를 만든다(에이전트 호출 없음). docs/decisions.md D37.

릴리즈 = CHANGELOG.md 갱신 커밋 + `v0.N` 태그 + zip 아카이브(기록 폴더 안). 배포(서버 업로드 등)는 하지 않는다.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from .deliverable import commit_all, ensure_repo, git, head, tags

_VERSION = re.compile(r"^v0\.(\d+)$")
CHANGELOG = "CHANGELOG.md"


def next_version(existing: list[str]) -> str:
    nums = [int(m.group(1)) for t in existing if (m := _VERSION.match(t))]
    return f"v0.{max(nums, default=0) + 1}"


def _changelog_entry(version: str, run_id: str, request: str, notes: str) -> str:
    first = (request.strip().splitlines() or [""])[0]
    body = "\n".join(f"  {ln}" if ln.strip() else "" for ln in notes.strip().splitlines())
    return f"## {version} ({date.today().isoformat()})\n\n- 요청: {first}\n- 실행 기록: {run_id}\n- 내용:\n{body}\n\n"


def _find_release(wd: Path, run_id: str) -> tuple[str, str] | None:
    """이 실행이 이미 만든 릴리즈(태그, 커밋)를 찾는다. 릴리즈 커밋 본문의 `Run-Id:` 줄로 알아본다."""
    for tag in reversed(tags(wd, "v")):
        if not _VERSION.match(tag):
            continue
        body = git(wd, "log", "-1", "--format=%B", tag).stdout
        if f"Run-Id: {run_id}" in body.splitlines():
            return tag, git(wd, "rev-list", "-n1", tag).stdout.strip()
    return None


def _archive(wd: Path, version: str, archive_dir: Path) -> Path:
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive = (archive_dir / f"{wd.name}-{version}.zip").resolve()  # git 은 작업 폴더에서 실행되므로 절대 경로로 넘긴다
    git(wd, "archive", "--format=zip", f"--prefix={wd.name}-{version}/", "-o", str(archive), version)
    return archive


def make_release(wd: Path, run_id: str, request: str, notes: str, archive_dir: Path) -> dict:
    """릴리즈를 만든다. 원자적이다: 중간에 실패하면 태그·릴리즈 커밋·CHANGELOG 를 되돌린다(N4).
    같은 실행(`run_id`)이 이미 릴리즈했다면(이어하기) 버전을 늘리지 않고 그 릴리즈의 아카이브만 다시 만든다."""
    ensure_repo(wd)
    first = (request.strip().splitlines() or [""])[0][:72]
    commit_all(wd, f"run {run_id}: {first}")  # 릴리즈 커밋에 코드 변경이 섞이지 않게 작업 내용을 먼저 커밋한다
    done = _find_release(wd, run_id)
    if done:
        version, commit = done
        return {"version": version, "tag": version, "commit": commit, "archive": str(_archive(wd, version, archive_dir)), "changelog": CHANGELOG}
    before = head(wd)
    version = next_version(tags(wd))
    path = wd / CHANGELOG
    existed = path.is_file()
    old = path.read_text(encoding="utf-8") if existed else ""
    title = "# Changelog\n\n"
    body = old[len(title):] if old.startswith(title) else old
    tagged = False
    try:
        path.write_text(title + _changelog_entry(version, run_id, request, notes) + body, encoding="utf-8", newline="\n")
        commit_all(wd, f"release {version}\n\nRun-Id: {run_id}")
        commit = head(wd)
        git(wd, "tag", version, commit)
        tagged = True
        archive = _archive(wd, version, archive_dir)
    except Exception:
        if tagged:
            git(wd, "tag", "-d", version, check=False)
        if before:
            git(wd, "reset", "--hard", "-q", before, check=False)  # 릴리즈 커밋과 CHANGELOG 변경을 되돌린다
        elif not existed:
            path.unlink(missing_ok=True)
        raise
    return {"version": version, "tag": version, "commit": commit, "archive": str(archive), "changelog": CHANGELOG}
