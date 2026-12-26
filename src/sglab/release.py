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


def make_release(wd: Path, run_id: str, request: str, notes: str, archive_dir: Path) -> dict:
    ensure_repo(wd)
    first = (request.strip().splitlines() or [""])[0][:72]
    commit_all(wd, f"run {run_id}: {first}")  # 릴리즈 커밋에 코드 변경이 섞이지 않게 작업 내용을 먼저 커밋한다
    version = next_version(tags(wd))
    path = wd / CHANGELOG
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    title = "# Changelog\n\n"
    body = old[len(title):] if old.startswith(title) else old
    path.write_text(title + _changelog_entry(version, run_id, request, notes) + body, encoding="utf-8", newline="\n")
    commit_all(wd, f"release {version}")
    commit = head(wd)
    git(wd, "tag", version, commit)
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive = (archive_dir / f"{wd.name}-{version}.zip").resolve()  # git 은 작업 폴더에서 실행되므로 절대 경로로 넘긴다
    git(wd, "archive", "--format=zip", f"--prefix={wd.name}-{version}/", "-o", str(archive), version)
    return {"version": version, "tag": version, "commit": commit, "archive": str(archive.resolve()), "changelog": CHANGELOG}
