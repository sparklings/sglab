"""웹 UI 가 `sglab run` 을 시작·이어하기 위한 실행 관리. docs/decisions.md D40.

실행은 하위 프로세스(`python -m sglab run ... --yes`)로 돌린다. 게이트에서는 `run` 이 stdin 이 닫혀 `gate-pending` 으로 멈추고,
사람의 응답은 `--resume <기록> --gate-answer 게이트=응답` 으로 이어서 처리한다(기존 이어하기 재생을 그대로 쓴다).
권한 모드·작업 폴더·타임아웃은 서버 시작 때 정한 값뿐이며 웹 요청으로 바꿀 수 없다(D29 불변). 한 번에 하나만 돌린다.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Protocol

MAX_REQUEST = 4000
MAX_ANSWER = 2000
_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")


class JobError(ValueError):
    """요청이 잘못됐다(입력 검증, 상태 불일치). HTTP 400/409 로 바뀐다."""


class JobBusy(JobError):
    """이미 실행 중인 작업이 있다(HTTP 409)."""


class Proc(Protocol):
    def poll(self) -> int | None: ...


@dataclass
class ControlConfig:
    factory: Path
    workdir: Path
    log_dir: Path
    model: str | None = None
    stage_timeout: int | None = None
    max_steps: int = 50


def launch(cmd: list[str], run_dir: Path) -> subprocess.Popen:
    """하위 프로세스를 띄운다. 진행 출력(stderr)은 기록 폴더의 progress.log 에 쌓는다."""
    run_dir.mkdir(parents=True, exist_ok=True)
    log = open(run_dir / "progress.log", "ab")  # noqa: SIM115 - 하위 프로세스가 끝날 때까지 열어 둔다
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log, creationflags=flags)
    finally:
        log.close()  # 자식이 핸들을 이미 물려받았다


class JobManager:
    def __init__(self, config: ControlConfig, launcher: Callable[[list[str], Path], Proc] = launch):
        self.config = config
        self.launcher = launcher
        self._procs: dict[str, Proc] = {}

    # ---- 상태 ----
    def running_ids(self) -> set[str]:
        self._procs = {i: p for i, p in self._procs.items() if p.poll() is None}
        return set(self._procs)

    def is_running(self, run_id: str) -> bool:
        return run_id in self.running_ids()

    # ---- 동작 ----
    def start(self, request: str) -> str:
        request = request.strip()
        if not request:
            raise JobError("요청이 비어 있습니다.")
        if len(request) > MAX_REQUEST:
            raise JobError(f"요청이 너무 깁니다({MAX_REQUEST}자 이하).")
        self._ensure_idle()
        run_id = self._new_id()
        (self.config.log_dir / run_id).mkdir(parents=True)  # 이름을 선점한다. 시작 실패 사유(progress.log)도 여기에 남는다
        cmd = self._base("run", run_id) + ["--request", request, "--run-id", run_id]
        self._spawn(run_id, cmd)
        return run_id

    def answer_gate(self, run_id: str, answer: str) -> None:
        answer = answer.strip()
        if not answer:
            raise JobError("응답이 비어 있습니다.")
        if len(answer) > MAX_ANSWER:
            raise JobError(f"응답이 너무 깁니다({MAX_ANSWER}자 이하).")
        run_dir = self._run_dir(run_id)
        result = self._result(run_dir)
        pending = result.get("pendingGate")
        if result.get("status") != "gate-pending" or not isinstance(pending, dict) or not pending.get("gate"):
            raise JobError("이 실행은 게이트 응답을 기다리고 있지 않습니다.")
        self._ensure_idle()
        self._spawn(run_id, self._base("resume", run_id, run_dir) + ["--gate-answer", f"{pending['gate']}={answer}"])

    def resume(self, run_id: str) -> None:
        run_dir = self._run_dir(run_id)
        if self._result(run_dir).get("status") == "completed":
            raise JobError("이미 완료된 실행입니다.")
        self._ensure_idle()
        self._spawn(run_id, self._base("resume", run_id, run_dir))

    # ---- 내부 ----
    def _ensure_idle(self) -> None:
        if self.running_ids():
            raise JobBusy("다른 실행이 진행 중입니다. 끝난 뒤에 다시 시도하세요.")

    def _new_id(self) -> str:
        base = datetime.now().strftime("%Y%m%d-%H%M%S")
        run_id, n = base, 1
        while (self.config.log_dir / run_id).exists():
            n += 1
            run_id = f"{base}-{n}"
        return run_id

    def _run_dir(self, run_id: str) -> Path:
        d = self.config.log_dir / run_id
        if not _ID.match(run_id) or not (d / "meta.json").is_file():
            raise JobError("그런 실행 기록이 없습니다.")
        return d

    @staticmethod
    def _result(run_dir: Path) -> dict:
        try:
            data = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _base(self, mode: str, run_id: str, run_dir: Path | None = None) -> list[str]:
        c = self.config
        cmd = [sys.executable, "-m", "sglab", "run", str(c.factory), "--yes", "--format", "json", "--max-steps", str(c.max_steps)]
        if mode == "resume":
            cmd += ["--resume", str(run_dir)]
        else:
            cmd += ["--workdir", str(c.workdir), "--log-dir", str(c.log_dir)]
            if c.model:
                cmd += ["--model", c.model]
            if c.stage_timeout:
                cmd += ["--stage-timeout", str(c.stage_timeout)]
        if mode == "resume":
            cmd += ["--log-dir", str(c.log_dir)]
        return cmd

    def _spawn(self, run_id: str, cmd: list[str]) -> None:
        self._procs[run_id] = self.launcher(cmd, self.config.log_dir / run_id)
