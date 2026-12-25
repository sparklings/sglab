"""verify stage: 결과물을 결정적으로 점검한다(에이전트 호출 없음). docs/decisions.md D37.

`uv run pytest` 와 서버 없는 점검 도구(`probe_deliverable.py`)를 돌려 통과 여부를 정한다. 서버 기동 스모크는 격리가
없는 동안 하지 않는다(D34). 이 모듈은 `uv` 를 부르므로 테스트에서는 `runner` 를 바꿔 끼운다.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

PROBE_SCRIPT = Path(__file__).with_name("probe_deliverable.py")
Runner = Callable[[list[str], Path, int], tuple[int, str]]


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class VerifyResult:
    passed: bool
    checks: list[Check] = field(default_factory=list)

    @property
    def summary(self) -> str:
        head = "통과" if self.passed else "실패"
        lines = [f"verify {head}"]
        lines += [f"- {c.name}: {'통과' if c.ok else '실패'}" + (f" ({c.detail})" if c.detail else "") for c in self.checks]
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"passed": self.passed, "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in self.checks]}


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


def run_verify(workdir: Path, runner: Runner = default_runner, timeout: int = 300) -> VerifyResult:
    checks: list[Check] = []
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
    return VerifyResult(all(c.ok for c in checks), checks)
