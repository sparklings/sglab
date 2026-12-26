"""실행이 결과물에 만든 변경 보기(P7, D70). 파일 목록과 diff 를 돌려준다(에이전트 호출 없음, 비용 0).

- 끝난 실행: 기준 커밋(실행 시작 때의 HEAD)과 결과 커밋 사이.
- 게이트에서 멈춘 실행: 기준 커밋과 작업 폴더 사이(아직 커밋 전이다). 추적 안 된 새 파일도 포함한다.
작업 폴더·인덱스는 바꾸지 않는다(`git add -N` 같은 것을 쓰지 않고 새 파일은 직접 읽어 diff 모양으로 만든다).
크기 상한을 넘으면 자르고 잘렸다고 표시한다.
"""

from __future__ import annotations

from pathlib import Path

from .deliverable import git

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # 커밋이 하나도 없던 때의 기준(빈 트리)
_Q = ["-c", "core.quotepath=false"]
MAX_FILES, MAX_FILE_CHARS, MAX_TOTAL_CHARS, MAX_READ = 60, 8000, 120_000, 2_000_000
_STATUS = {"A": "added", "M": "modified", "D": "deleted", "R": "modified", "C": "added", "T": "modified"}


def _cut(text: str, limit: int) -> tuple[str, bool]:
    return (text[:limit] + "\n… (잘림)", True) if len(text) > limit else (text, False)


def _body(raw: str) -> str:
    """git diff 출력에서 머리글을 빼고 `@@` 부터 남긴다."""
    lines = raw.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("@@"):
            return "\n".join(lines[i:])
    return ""


def _untracked(wd: Path, path: str, with_diff: bool, max_chars: int) -> dict:
    f = wd / path
    try:
        data = f.read_bytes()[:MAX_READ]
    except OSError:
        data = b""
    if b"\x00" in data:
        return {"path": path, "status": "added", "added": 0, "deleted": 0, "binary": True, "diff": "", "truncated": False}
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    diff, cut = ("", False)
    if with_diff:
        diff, cut = _cut(f"@@ -0,0 +1,{len(lines)} @@\n" + "\n".join("+" + ln for ln in lines), max_chars)
    return {"path": path, "status": "added", "added": len(lines), "deleted": 0, "binary": False, "diff": diff, "truncated": cut}


def run_changes(workdir: Path, base: str | None, commit: str | None, *, with_diff: bool = True, max_files: int = MAX_FILES,
                max_file_chars: int = MAX_FILE_CHARS, max_total_chars: int = MAX_TOTAL_CHARS) -> dict:
    """`commit` 이 있으면 base..commit, 없으면 base 와 작업 폴더(추적 안 된 파일 포함)."""
    wd = Path(workdir)
    old = base or EMPTY_TREE
    span = [old, commit] if commit else [old]
    has_head = git(wd, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode == 0
    files: list[dict] = []
    if commit or has_head:
        status = {}
        for ln in git(wd, *_Q, "diff", "--name-status", *span).stdout.splitlines():
            parts = ln.split("\t")
            if len(parts) >= 2:
                status[parts[-1]] = _STATUS.get(parts[0][:1], "modified")
        for ln in git(wd, *_Q, "diff", "--numstat", *span).stdout.splitlines():
            a, d, *rest = ln.split("\t")
            path = rest[-1] if rest else ""
            if not path:
                continue
            binary = a == "-"
            files.append({"path": path, "status": status.get(path, "modified"), "added": 0 if binary else int(a), "deleted": 0 if binary else int(d),
                          "binary": binary, "diff": "", "truncated": False})
    if not commit:
        for path in [p for p in git(wd, *_Q, "ls-files", "--others", "--exclude-standard").stdout.splitlines() if p]:
            files.append(_untracked(wd, path, False, max_file_chars) | {"_new": True})
    files.sort(key=lambda f: f["path"])
    total_added, total_deleted, count = sum(f["added"] for f in files), sum(f["deleted"] for f in files), len(files)
    shown = files[:max_files]
    truncated = count > len(shown)
    budget = max_total_chars
    if with_diff:
        for f in shown:
            if f["binary"]:
                continue
            if f.pop("_new", False):
                full = _untracked(wd, f["path"], True, max_file_chars)
                f["diff"], f["truncated"] = full["diff"], full["truncated"]
            else:
                raw = git(wd, *_Q, "diff", *span, "--", f["path"]).stdout
                f["diff"], f["truncated"] = _cut(_body(raw), max_file_chars)
            if len(f["diff"]) > budget:
                f["diff"], f["truncated"] = _cut(f["diff"], max(budget, 0))
            budget -= len(f["diff"])
            truncated = truncated or f["truncated"]
    for f in shown:
        f.pop("_new", None)
    return {"mode": "commit" if commit else "worktree", "base": base, "commit": commit, "fileCount": count, "added": total_added,
            "deleted": total_deleted, "truncated": truncated, "files": shown}
