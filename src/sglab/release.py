"""release stage: 결과물 git 저장소에 버전 태그와 변경 이력, 아카이브를 만든다(에이전트 호출 없음). docs/decisions.md D37.

릴리즈 = CHANGELOG.md 갱신 커밋 + `v0.N`(minor) 또는 `v0.N.P`(patch) 태그 + zip 아카이브(기록 폴더 안). 배포(서버 업로드 등)는 하지 않는다.
최신 릴리즈는 `cancel_release` 로 취소할 수 있다(D60).
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from .deliverable import commit_all, ensure_repo, git, head, tags

_VERSION = re.compile(r"^v0\.(\d+)(?:\.(\d+))?$")
CHANGELOG = "CHANGELOG.md"
BUMPS = ("minor", "patch")
CANCELED_PREFIX = "canceled/"


class ReleaseError(Exception):
    """릴리즈를 만들거나 취소할 수 없다(사람이 고칠 수 있는 사유)."""


def _key(tag: str) -> tuple[int, int] | None:
    m = _VERSION.match(tag)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else None


def latest_version(existing: list[str]) -> str | None:
    """`v0.N` 과 `v0.N.P` 태그 중 가장 높은 것(숫자 순서). 없으면 None."""
    keyed = [(k, t) for t in existing if (k := _key(t))]
    return max(keyed)[1] if keyed else None


def next_version(existing: list[str], bump: str = "minor") -> str:
    """minor 는 `v0.(N+1)`, patch 는 `v0.N.(P+1)`. 릴리즈가 없으면 bump 와 무관하게 `v0.1`."""
    if bump not in BUMPS:
        raise ValueError(f"bump 는 {'·'.join(BUMPS)} 중 하나여야 합니다: {bump}")
    last = latest_version(existing)
    if last is None:
        return "v0.1"
    n, p = _key(last)  # type: ignore[misc]
    return f"v0.{n + 1}" if bump == "minor" else f"v0.{n}.{p + 1}"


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


def make_release(wd: Path, run_id: str, request: str, notes: str, archive_dir: Path, bump: str = "minor") -> dict:
    """릴리즈를 만든다. 원자적이다: 중간에 실패하면 태그·릴리즈 커밋·CHANGELOG 를 되돌린다(N4).
    같은 실행(`run_id`)이 이미 릴리즈했다면(이어하기) 버전을 늘리지 않고 그 릴리즈의 아카이브만 다시 만든다."""
    ensure_repo(wd)
    first = (request.strip().splitlines() or [""])[0][:72]
    commit_all(wd, f"run {run_id}: {first}")  # 릴리즈 커밋에 코드 변경이 섞이지 않게 작업 내용을 먼저 커밋한다
    done = _find_release(wd, run_id)
    if done:
        version, commit = done
        return {"version": version, "tag": version, "commit": commit, "archive": str(_archive(wd, version, archive_dir)), "changelog": CHANGELOG, "bump": bump}
    before = head(wd)
    version = next_version(tags(wd), bump)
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
    return {"version": version, "tag": version, "commit": commit, "archive": str(archive), "changelog": CHANGELOG, "bump": bump}


def release_tags(wd: Path) -> dict[str, str]:
    """결과물 저장소의 태그 이름 → 커밋 해시(릴리즈 상태 표시용). 저장소가 아니거나 git 이 실패하면 빈 값."""
    if not (wd / ".git").exists():
        return {}
    try:
        out = git(wd, "for-each-ref", "refs/tags", "--format=%(refname:short) %(objectname)").stdout
    except Exception:  # noqa: BLE001 - 표시용이라 실패해도 화면을 막지 않는다
        return {}
    return {name: sha for name, sha in (ln.split(" ", 1) for ln in out.splitlines() if " " in ln)}


def cancel_release(wd: Path, version: str | None = None) -> dict:
    """최신 릴리즈를 취소한다(D60). 릴리즈 커밋을 `git revert` 로 되돌리고(이력은 지우지 않는다) 태그를 `canceled/<버전>` 으로 옮긴다.
    중간 릴리즈는 취소할 수 없고(뒤 릴리즈가 그 위에 쌓였다), 커밋하지 않은 변경이 있으면 거절한다. 아카이브 zip 은 지우지 않는다."""
    if not (wd / ".git").exists():
        raise ReleaseError(f"{wd} 는 git 저장소가 아니어서 릴리즈가 없습니다.")
    latest = latest_version(tags(wd, "v"))
    if latest is None:
        raise ReleaseError("취소할 릴리즈가 없습니다.")
    if version and version != latest:
        raise ReleaseError(f"최신 릴리즈({latest})만 취소할 수 있습니다. 요청한 버전: {version}")
    if git(wd, "status", "--porcelain").stdout.strip():
        raise ReleaseError("커밋하지 않은 변경이 있습니다. 커밋하거나 되돌린 뒤 다시 시도하세요.")
    commit = git(wd, "rev-list", "-n1", latest).stdout.strip()
    if git(wd, "revert", "--no-edit", commit, check=False).returncode != 0:
        git(wd, "revert", "--abort", check=False)
        raise ReleaseError(f"릴리즈 커밋 {commit[:8]} 을 되돌리다 충돌했습니다(이후 변경이 변경 이력을 건드렸습니다). 직접 처리하세요.")
    git(wd, "tag", CANCELED_PREFIX + latest, commit)
    git(wd, "tag", "-d", latest)
    return {"version": latest, "tag": CANCELED_PREFIX + latest, "commit": commit, "revert": head(wd)}
