"""verify stage: 결과물을 결정적으로 점검한다(에이전트 호출 없음). docs/decisions.md D37.

`uv run pytest` 와 서버 없는 점검 도구(`probe_deliverable.py`, Flask 앱일 때)에 이어 sglab 이 서버를 임시 DB 로 띄워 보는 "서버 점검"(D62), 또는 진입 스크립트의
`--help` 실행 점검(CLI·스크립트일 때)을 돌려 통과 여부를 정한다. 이 모듈은 `uv` 를 부르므로 테스트에서는 `runner` 를 바꿔 끼운다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .deliverable import GitError, git, tags
from .release import latest_version

PROBE_SCRIPT = Path(__file__).with_name("probe_deliverable.py")
Runner = Callable[[list[str], Path, int], tuple[int, str]]


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    blocking: bool = True  # False 면 실패해도 verify 를 막지 않고 경고로만 남긴다(회귀 검사)
    extra: list["Check"] = field(default_factory=list)  # 같은 서버 기동에서 함께 얻은 다른 점검(확인 시나리오, D71)


@dataclass
class VerifyResult:
    passed: bool
    checks: list[Check] = field(default_factory=list)

    @property
    def summary(self) -> str:
        head = "통과" if self.passed else "실패"
        lines = [f"verify {head}"]
        lines += [f"- {c.name}: {'통과' if c.ok else ('실패' if c.blocking else '경고')}" + (f" ({c.detail})" if c.detail else "") for c in self.checks]
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"passed": self.passed, "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail, "blocking": c.blocking} for c in self.checks]}


def default_runner(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}  # sglab 자신의 가상환경이 결과물 환경을 가리지 않게
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 124, f"{timeout}초 안에 끝나지 않았습니다."
    except OSError as err:
        return 127, str(err)
    return p.returncode, (p.stdout + "\n" + p.stderr).strip()


def _last_line(text: str, *needles: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if any(n in ln for n in needles):
            return ln[:160]
    return lines[-1][:160] if lines else ""


def has_flask_app(workdir: Path) -> bool:
    app = workdir / "app.py"
    return app.is_file() and "create_app" in app.read_text(encoding="utf-8", errors="replace")


def entry_script(workdir: Path) -> Path | None:
    """Flask 앱이 아닌 결과물의 진입 스크립트. 작업 폴더 바로 아래 `.py` 중 테스트·설정 파일을 빼고
    `argparse` 또는 `__main__` 을 가진 것이 **하나뿐일 때만** 돌려준다(여럿이면 어느 것이 본체인지 모른다)."""
    found = []
    for f in sorted(workdir.glob("*.py")):
        if f.name.startswith(("test_", "conftest", "setup")) or f.name.endswith("_test.py"):
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if "argparse" in text or "__main__" in text:
            found.append(f)
    return found[0] if len(found) == 1 else None


_TEST_DEF = re.compile(r"^\s*(?:async\s+)?def (test_\w+)", re.M)
REGRESS_DIR = ".regress_prev"


def previous_release(workdir: Path) -> str | None:
    """가장 최근 릴리즈 태그(`v0.N`·`v0.N.P` 중 최댓값). 저장소가 아니거나 릴리즈가 없으면 None."""
    if not (workdir / ".git").exists():
        return None
    try:
        return latest_version(tags(workdir, "v"))
    except GitError:
        return None


def _test_names(root: Path) -> set[str]:
    names: set[str] = set()
    for f in root.rglob("test_*.py"):
        names |= set(_TEST_DEF.findall(f.read_text(encoding="utf-8", errors="replace")))
    return names


def regression_check(workdir: Path, runner: Runner, timeout: int) -> Check | None:
    """이전 릴리즈의 `tests/` 를 새 코드에 돌린다(N7). 경고만 하고 막지 않는다: 요청이 동작을 일부러 바꿨다면 이전 테스트가 실패하는 것이 맞다.
    실패한 테스트와, 지금은 없어진 이전 테스트 이름을 알려서 릴리즈 승인 때 사람이 "의도한 변경인지" 보게 한다."""
    tag = previous_release(workdir)
    if tag is None:
        return None
    dest = workdir / REGRESS_DIR
    try:
        shutil.rmtree(dest, ignore_errors=True)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "prev.zip"
            if git(workdir, "archive", "--format=zip", "-o", str(archive), tag, "tests", check=False).returncode != 0:
                return None  # 이전 릴리즈에 tests/ 가 없다
            dest.mkdir()
            with zipfile.ZipFile(archive) as z:
                z.extractall(dest)
        old_names = _test_names(dest)
        gone = sorted(old_names - _test_names(workdir / "tests")) if (workdir / "tests").is_dir() else sorted(old_names)
        rc, out = runner(["uv", "run", "pytest", "-q", REGRESS_DIR, "-p", "no:cacheprovider"], workdir, timeout)
    except (GitError, OSError, zipfile.BadZipFile):
        return None
    finally:
        shutil.rmtree(dest, ignore_errors=True)
    failed = sorted(set(re.findall(r"FAILED \S*?::(\w+)", out)))
    notes = []
    if rc != 0:
        notes.append(f"이전 릴리즈 {tag} 의 테스트가 새 코드에서 실패: " + (", ".join(failed[:8]) if failed else _last_line(out, "failed", "error")))
    if gone:
        notes.append(f"{tag} 에 있던 테스트 {len(gone)}개가 삭제·이름 변경됨: " + ", ".join(gone[:8]))
    if notes:
        return Check("회귀 검사", rc == 0, "; ".join(notes) + " — 의도한 동작 변경인지 확인", blocking=False)
    return Check("회귀 검사", True, f"{tag} 테스트 통과", blocking=False)


def _scenario_notes(workdir: Path, since: float | None) -> tuple[list[dict] | None, list[Check]]:
    """스펙의 확인 시나리오(D71). 형식이 틀리면 막는 점검, 없거나 오래된 것이면 막지 않는 안내를 돌려준다."""
    from . import scenarios as sc
    found, note = sc.load(workdir, since)
    if note.startswith(sc.ERROR_PREFIX):
        return None, [Check("확인 시나리오", False, note)]
    if found is None:
        why = note or "스펙에 sglab-checks 블록이 없다(스펙 단계를 건너뛴 작은 변경이면 정상)"
        return None, [Check("확인 시나리오", True, f"없음 — 요구 대조를 하지 못했다. {why}", blocking=False)]
    return found, []


def run_verify(workdir: Path, runner: Runner = default_runner, timeout: int = 300,
               server_check: Callable[[Path], Check | None] | None = None, checks_since: float | None = None) -> VerifyResult:
    """`server_check` 는 서버를 띄운 점검(D62). 생략하면 기본 runner 일 때만 실제로 띄우고, runner 를 바꿔 끼운 시험에서는 하지 않는다.
    `checks_since` 는 실행 시작 시각: 이보다 먼저 쓴 SPEC.md 의 확인 시나리오는 이전 실행의 것이라 쓰지 않는다(D71)."""
    workdir = Path(workdir).resolve()  # 하위 명령이 cwd=workdir 에서 같은 경로를 인자로 받으므로 상대 경로면 겹쳐 깨진다
    checks: list[Check] = []
    real = runner is default_runner  # 시험에서 runner 를 바꿔 끼웠으면 시나리오를 다루지 않는다
    rc, out = runner(["uv", "run", "pytest", "-q"], workdir, timeout)
    checks.append(Check("pytest", rc == 0, _last_line(out, "passed", "failed", "error", "no tests")))
    if has_flask_app(workdir):
        rc, out = runner(["uv", "run", "--project", str(workdir), "python", str(PROBE_SCRIPT), str(workdir)], workdir, timeout)
        detail = ""
        try:
            last = json.loads([ln for ln in out.splitlines() if ln.startswith("{")][-1])
            detail = ", ".join(last.get("실패", [])) if rc else f"{len(last) - 1}개 시험"
        except (IndexError, ValueError):
            detail = _last_line(out)
        checks.append(Check("점검 도구", rc == 0, detail))
        if rc == 0:  # 점검 도구가 통과한 Flask 앱만 실제로 서버를 띄워 본다(실패했으면 어차피 verify 가 실패한다)
            scn, notes = _scenario_notes(workdir, checks_since) if real else (None, [])
            if server_check is None and runner is default_runner:
                from .server_smoke import smoke_server
                server_check = lambda wd: smoke_server(wd, scenarios=scn)  # noqa: E731
            extra = server_check(workdir) if server_check else None
            if extra is not None:
                checks.append(extra)
                checks.extend(extra.extra)
            if not (extra is not None and extra.extra):
                checks.extend(notes)
    elif (script := entry_script(workdir)) is not None:  # CLI·데이터 스크립트: 실제로 실행되는지 `--help` 로 확인(N3)
        rc, out = runner(["uv", "run", "python", script.name, "--help"], workdir, 60)
        checks.append(Check("실행 점검", rc == 0, f"{script.name} --help" if rc == 0 else _last_line(out, "Error", "error")))
        if rc == 0 and runner is default_runner:  # 확인 시나리오(CLI): 인자·표준입력을 넣어 실제로 실행해 본다(D71)
            from . import scenarios as sc
            scn, notes = _scenario_notes(workdir, checks_since)
            res = sc.to_check(sc.run_cli(script, workdir, scn or []))
            checks.extend([res] if res else notes if scn is None else [])
    reg = regression_check(workdir, runner, timeout)
    if reg is not None:
        checks.append(reg)
    return VerifyResult(all(c.ok for c in checks if c.blocking), checks)
