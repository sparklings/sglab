"""웹 UI 가 `sglab run` 을 시작·이어하기 위한 실행 관리. docs/decisions.md D40.

실행은 하위 프로세스(`python -m sglab run ... --yes`)로 돌린다. 한 번에 하나만 돌리고 나머지는 **대기열**(최대 20개, 파일에 저장해 서버를 다시 켜도 유지)에서 차례를 기다린다(D41). 게이트에서는 `run` 이 stdin 이 닫혀 `gate-pending` 으로 멈추고,
사람의 응답은 `--resume <기록> --gate-answer 게이트=응답` 으로 이어서 처리한다(기존 이어하기 재생을 그대로 쓴다).
권한 모드·작업 폴더·타임아웃은 서버 시작 때 정한 값뿐이며 웹 요청으로 바꿀 수 없다(D29 불변). 한 번에 하나만 돌린다.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Protocol

from . import projects

MAX_REQUEST = 4000
MAX_ANSWER = 2000
MAX_QUEUE = 20
MAX_PLAN = 200_000
PLAN_FILES = {"spec": "SPEC.md"}  # 게이트가 이 stage 에서 멈췄을 때 사람이 고칠 수 있는 계획 문서(작업 폴더 루트, D48)
QUEUE_FILE = ".queue.json"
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
    max_cost: float | None = None
    retries: int = 0
    max_verify_failures: int | None = None
    max_review_rounds: int | None = None
    root: Path | None = None  # 결과물들이 들어 있는 폴더(D69). 있으면 `workdir` 는 지금 고른 결과물 폴더를 따라간다. 없으면 옛 단일 작업 폴더 방식


def launch(cmd: list[str], run_dir: Path) -> subprocess.Popen:
    """하위 프로세스를 띄운다. 진행 출력(stderr)은 기록 폴더의 progress.log 에 쌓는다."""
    run_dir.mkdir(parents=True, exist_ok=True)
    log = open(run_dir / "progress.log", "ab")  # noqa: SIM115 - 하위 프로세스가 끝날 때까지 열어 둔다
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log, creationflags=flags)
    finally:
        log.close()  # 자식이 핸들을 이미 물려받았다


END_FILE = "job-end.json"  # 웹에서 중단했거나(cancelled) 서버가 죽어 끊긴(interrupted) 실행의 표지(D45)


def kill_tree(proc: Proc) -> None:
    """실행 중인 프로세스를 자식까지 끝낸다. `python -m sglab run` 은 `claude` 를 따로 띄우므로 트리째 끝낸다."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)  # type: ignore[attr-defined]
    else:
        proc.terminate()  # type: ignore[attr-defined]
    try:
        proc.wait(timeout=5)  # type: ignore[attr-defined]
    except subprocess.TimeoutExpired:
        proc.kill()  # type: ignore[attr-defined]


def write_end(run_dir: Path, status: str) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / END_FILE).write_text(json.dumps({"status": status, "at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False),
                                    encoding="utf-8", newline="\n")


JOB_FILE = "job.json"  # 서버가 띄운 하위 프로세스의 pid·시작 시각·종료 코드(서버가 죽은 뒤에도 남는다, D45)


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True, check=False).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class PidProc:
    """서버가 다시 켜지기 전에 시작한, 살아 있는 하위 프로세스(고아). pid 만 알고 있다."""

    def __init__(self, pid: int, alive: Callable[[int], bool] = pid_alive) -> None:
        self.pid, self._alive = pid, alive

    def poll(self) -> int | None:
        return None if self._alive(self.pid) else 0

    def wait(self, timeout: float | None = None) -> int:
        end = time.monotonic() + (timeout or 0)
        while self._alive(self.pid):
            if time.monotonic() >= end:
                raise subprocess.TimeoutExpired(str(self.pid), timeout or 0)
            time.sleep(0.1)
        return 0

    def terminate(self) -> None:
        os.kill(self.pid, 15)

    def kill(self) -> None:
        os.kill(self.pid, 9)


def _read(p: Path) -> dict:
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class JobManager:
    def __init__(self, config: ControlConfig, launcher: Callable[[list[str], Path], Proc] = launch, killer: Callable[[Proc], None] = kill_tree,
                 alive: Callable[[int], bool] = pid_alive):
        self.config = config
        self.launcher = launcher
        self.killer = killer
        self._alive = alive
        self._orphans: dict[str, int] = {}  # 서버를 다시 켜기 전에 시작해 아직 살아 있는 실행
        self._procs: dict[str, Proc] = {}
        self._lock = threading.RLock()  # pump 스레드와 요청 처리 스레드가 함께 쓴다
        self._queue: list[dict] = self._load_queue()
        self.current_project: str | None = None
        if config.root is not None:
            self._init_project()
        self._reconcile()

    # ---- 결과물(프로젝트, D69) ----
    @property
    def projects_enabled(self) -> bool:
        return self.config.root is not None

    def _init_project(self) -> None:
        root = self.config.root
        names = projects.list_projects(root)
        saved = projects.read_current(self.config.log_dir)
        self._set_current(saved if saved in names else (names[0] if names else None))

    def _set_current(self, name: str | None) -> None:
        self.current_project = name
        self.config.workdir = projects.project_dir(self.config.root, name) if name else self.config.root
        if name:
            projects.write_current(self.config.log_dir, name)

    def project_list(self) -> list[dict]:
        return [projects.info(self.config.root, n) for n in projects.list_projects(self.config.root)] if self.projects_enabled else []

    def select_project(self, name: str) -> None:
        if not self.projects_enabled:
            raise JobError("결과물 목록을 쓰지 않는 모드입니다.")
        with self._lock:
            try:
                self._set_current(name.strip())
            except projects.ProjectError as err:
                raise JobError(str(err)) from err

    def create_project(self, name: str) -> None:
        if not self.projects_enabled:
            raise JobError("결과물 목록을 쓰지 않는 모드입니다.")
        with self._lock:
            try:
                projects.create(self.config.root, name.strip())
                self._set_current(name.strip())
            except projects.ProjectError as err:
                raise JobError(str(err)) from err

    def _workdir_for(self, project: str | None) -> Path:
        """이 요청이 일할 결과물 폴더. 목록을 쓰지 않으면 시작할 때 정한 작업 폴더 그대로."""
        if not self.projects_enabled:
            return self.config.workdir
        name = (project or "").strip() or self.current_project
        if not name:
            raise JobError("먼저 결과물을 만들거나 고르세요(예: blog).")
        try:
            return projects.project_dir(self.config.root, name)
        except projects.ProjectError as err:
            raise JobError(str(err)) from err

    def _run_workdir(self, run_id: str) -> Path:
        """실행이 일한 결과물 폴더(기록의 meta). 없으면 지금 보는 결과물."""
        try:
            wd = json.loads((self.config.log_dir / run_id / "meta.json").read_text(encoding="utf-8")).get("workdir")
        except (OSError, ValueError, AttributeError):
            wd = None
        return Path(wd) if wd else self.config.workdir

    # ---- 상태 ----
    def running_ids(self) -> set[str]:
        with self._lock:
            for run_id in [i for i, p in self._procs.items() if p.poll() is not None]:
                proc = self._procs.pop(run_id)
                self._update_job(run_id, exitCode=proc.poll())  # 끝난 것을 알아챘으면 남겨 둔다(서버가 죽어도 구분되게)
            for run_id, pid in list(self._orphans.items()):
                if not self._alive(pid):
                    del self._orphans[run_id]
                    self._mark_if_cut(self.config.log_dir / run_id)
            return set(self._procs) | set(self._orphans)

    def _reconcile(self) -> None:
        """서버를 다시 켤 때, 이전 서버가 띄운 실행 중 끊긴 것을 `interrupted` 로 정리한다. 아직 살아 있으면 고아로 기억한다(D45)."""
        log_dir = self.config.log_dir
        if not log_dir.is_dir():
            return
        queued = {q["runId"] for q in self._queue}
        for d in sorted(p for p in log_dir.iterdir() if (p / JOB_FILE).is_file() and p.name not in queued):
            job = _read(d / JOB_FILE)
            if "exitCode" in job or (d / END_FILE).exists() or self._finished_after_launch(d):
                continue
            pid = job.get("pid")
            if isinstance(pid, int) and self._alive(pid):
                self._orphans[d.name] = pid
            else:
                self._mark_if_cut(d)

    @staticmethod
    def _finished_after_launch(d: Path) -> bool:
        """시작한 뒤에 결과(run.json)가 쓰였으면 끝까지 돈 것이다."""
        return (d / "run.json").exists() and (d / "run.json").stat().st_mtime >= (d / JOB_FILE).stat().st_mtime

    def _mark_if_cut(self, d: Path) -> None:
        job = _read(d / JOB_FILE)
        if "exitCode" in job or (d / END_FILE).exists() or not (d / JOB_FILE).is_file() or self._finished_after_launch(d):
            return
        write_end(d, "interrupted")

    def _update_job(self, run_id: str, **fields: object) -> None:
        path = self.config.log_dir / run_id / JOB_FILE
        job = _read(path)
        if job:
            path.write_text(json.dumps({**job, **fields}, ensure_ascii=False), encoding="utf-8", newline="\n")

    def is_running(self, run_id: str) -> bool:
        return run_id in self.running_ids()

    def queue_info(self) -> list[dict]:
        with self._lock:
            return [{"runId": q["runId"], "kind": q["kind"], "request": q.get("request"), "queuedAt": q["queuedAt"], "position": i}
                    for i, q in enumerate(self._queue, 1)]

    def busy_ids(self) -> set[str]:
        """실행 중이거나 대기열에 있는 실행(응답·이어하기를 또 받지 않는다)."""
        with self._lock:
            return self.running_ids() | {q["runId"] for q in self._queue}

    def pump(self) -> None:
        """실행 중인 작업이 없으면 대기열 맨 앞을 시작한다. 서버가 주기적으로 부른다."""
        with self._lock:
            if self.running_ids() or not self._queue:
                return
            item = self._queue.pop(0)
            self._save_queue()
            run_dir = self.config.log_dir / item["runId"]
            (run_dir / END_FILE).unlink(missing_ok=True)  # 새로 시작하면 이전 중단 표지는 지운다
            proc = self.launcher(item["cmd"], run_dir)
            self._procs[item["runId"]] = proc
            pid = getattr(proc, "pid", None)
            if isinstance(pid, int):
                (run_dir / JOB_FILE).write_text(json.dumps({"pid": pid, "kind": item["kind"], "startedAt": datetime.now().isoformat(timespec="seconds")}),
                                                encoding="utf-8", newline="\n")

    # ---- 동작 ----
    def start(self, request: str, project: str | None = None) -> str:
        request = request.strip()
        if not request:
            raise JobError("요청이 비어 있습니다.")
        if len(request) > MAX_REQUEST:
            raise JobError(f"요청이 너무 깁니다({MAX_REQUEST}자 이하).")
        with self._lock:
            workdir = self._workdir_for(project)
            self._ensure_room()
            run_id = self._new_id()
            (self.config.log_dir / run_id).mkdir(parents=True)  # 이름을 선점한다. 시작 실패 사유(progress.log)도 여기에 남는다
            self._submit(run_id, "start", self._base("run", run_id, workdir=workdir) + ["--request", request, "--run-id", run_id], request=request)
            return run_id

    def answer_gate(self, run_id: str, answer: str) -> None:
        answer = answer.strip()
        if not answer:
            raise JobError("응답이 비어 있습니다.")
        if len(answer) > MAX_ANSWER:
            raise JobError(f"응답이 너무 깁니다({MAX_ANSWER}자 이하).")
        with self._lock:
            run_dir = self._run_dir(run_id)
            result = self._result(run_dir)
            pending = result.get("pendingGate")
            if result.get("status") != "gate-pending" or not isinstance(pending, dict) or not pending.get("gate"):
                raise JobError("이 실행은 게이트 응답을 기다리고 있지 않습니다.")
            self._ensure_not_busy(run_id)
            self._ensure_room()
            self._submit(run_id, "gate", self._base("resume", run_id, run_dir) + ["--gate-answer", f"{pending['gate']}={answer}"])

    # ---- 계획 문서 보기·고치기(D48) ----
    def _pending(self, run_id: str) -> tuple[Path, dict]:
        run_dir = self._run_dir(run_id)
        result = self._result(run_dir)
        pending = result.get("pendingGate")
        if result.get("status") != "gate-pending" or not isinstance(pending, dict) or not pending.get("gate"):
            raise JobError("이 실행은 게이트 응답을 기다리고 있지 않습니다.")
        return run_dir, pending

    def _plan_path(self, name: str, workdir: Path | None = None) -> Path | None:
        """작업 폴더 루트의 고정된 파일 하나만. 링크이거나 작업 폴더 밖이면 쓰지 않는다."""
        base = workdir or self.config.workdir
        path = base / name
        try:
            if path.is_symlink() or not path.is_file():
                return None
            path.resolve().relative_to(base.resolve())
        except (OSError, ValueError):
            return None
        return path

    def plan_info(self, run_id: str) -> dict | None:
        """게이트에서 멈춘 stage 의 계획 문서(이름·내용). 고칠 수 없는 게이트이거나 파일이 없으면 None."""
        with self._lock:
            try:
                _, pending = self._pending(run_id)
            except JobError:
                return None
            name = PLAN_FILES.get(str(pending.get("stage")))
            path = self._plan_path(name, self._run_workdir(run_id)) if name else None
            if path is None:
                return None
            try:
                return {"file": name, "content": path.read_text(encoding="utf-8").replace("\r\n", "\n")}
            except (OSError, ValueError):
                return None

    def edit_plan(self, run_id: str, content: str) -> None:
        """계획 문서를 사람이 고친 내용으로 쓰고(sglab 이 쓴다, 에이전트는 관여하지 않는다) 변경을 기록한 뒤 승인 응답을 보낸다.

        응답 문장에 직접 수정했다고 적어, 이후 stage 의 에이전트가 이력에서 보고 수정본을 따르게 한다."""
        with self._lock:
            run_dir, pending = self._pending(run_id)
            name = PLAN_FILES.get(str(pending.get("stage")))
            if name is None:
                raise JobError("이 게이트에서는 계획 문서를 고칠 수 없습니다.")
            self._ensure_not_busy(run_id)
            self._ensure_room()
            path = self._plan_path(name, self._run_workdir(run_id))
            if path is None:
                raise JobError(f"작업 폴더에 {name} 가 없거나 안전하지 않은 파일입니다.")
            text = content.replace("\r\n", "\n").replace("\r", "\n")
            if not text.strip():
                raise JobError("내용이 비어 있습니다.")
            if len(text) > MAX_PLAN:
                raise JobError(f"내용이 너무 깁니다({MAX_PLAN}자 이하).")
            old = path.read_text(encoding="utf-8").replace("\r\n", "\n")
            if text == old:
                raise JobError("바뀐 내용이 없습니다. 그냥 승인하세요.")
            diff = list(difflib.unified_diff(old.splitlines(), text.splitlines(), f"{name} (원본)", f"{name} (수정)", lineterm=""))
            added = sum(1 for x in diff if x.startswith("+") and not x.startswith("+++"))
            removed = sum(1 for x in diff if x.startswith("-") and not x.startswith("---"))
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(text, encoding="utf-8", newline="\n")
            tmp.replace(path)
            record_path = run_dir / "plan-edits.json"
            records: list = []
            try:
                loaded = json.loads(record_path.read_text(encoding="utf-8"))
                records = loaded if isinstance(loaded, list) else []
            except (OSError, ValueError):
                pass
            records.append({"at": datetime.now().isoformat(timespec="seconds"), "file": name, "gate": pending["gate"], "stage": pending.get("stage"),
                            "added": added, "removed": removed, "diff": "\n".join(diff[:400])})
            record_path.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
            answer = f"approved — 사용자가 {name} 을 직접 수정했다(+{added} -{removed}줄). {name} 의 현재 내용이 최종 계획이므로 그대로 따른다."
            self._submit(run_id, "gate", self._base("resume", run_id, run_dir) + ["--gate-answer", f"{pending['gate']}={answer}"])

    def resume(self, run_id: str) -> None:
        with self._lock:
            run_dir = self._run_dir(run_id)
            if self._result(run_dir).get("status") == "completed":
                raise JobError("이미 완료된 실행입니다.")
            self._ensure_not_busy(run_id)
            self._ensure_room()
            self._submit(run_id, "resume", self._base("resume", run_id, run_dir))

    def cancel(self, run_id: str) -> str:
        """대기열의 작업은 뺀다(`queued`). 실행 중인 작업은 프로세스 트리를 끝내고 `cancelled` 표지를 남긴다(`stopped`).

        호출·게이트 응답은 끝날 때마다 기록되므로 중단한 실행은 이어하기로 되살릴 수 있다(D45)."""
        with self._lock:
            for i, q in enumerate(self._queue):
                if q["runId"] == run_id:
                    del self._queue[i]
                    self._save_queue()
                    if q["kind"] == "start":
                        try:
                            (self.config.log_dir / run_id).rmdir()  # 서버가 만든 빈 폴더만 지운다(기록이 생겼으면 남는다)
                        except OSError:
                            pass
                    return "queued"
            if self.is_running(run_id):
                proc = self._procs.pop(run_id, None) or PidProc(self._orphans.pop(run_id), self._alive)
                self.killer(proc)
                write_end(self.config.log_dir / run_id, "cancelled")
                return "stopped"
            raise JobError("실행 중이거나 대기열에 있는 작업이 아닙니다.")

    # ---- 내부 ----
    def _ensure_not_busy(self, run_id: str) -> None:
        if run_id in self.busy_ids():
            raise JobBusy("이 실행은 이미 실행 중이거나 대기열에 있습니다.")

    def _ensure_room(self) -> None:
        if len(self._queue) >= MAX_QUEUE:
            raise JobBusy(f"대기열이 가득 찼습니다({MAX_QUEUE}개). 끝난 뒤에 다시 시도하세요.")

    def _queue_path(self) -> Path:
        return self.config.log_dir / QUEUE_FILE

    def _load_queue(self) -> list[dict]:
        try:
            data = json.loads(self._queue_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [q for q in data if isinstance(q, dict) and {"runId", "kind", "cmd", "queuedAt"} <= q.keys()] if isinstance(data, list) else []

    def _save_queue(self) -> None:
        self.config.log_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._queue_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(self._queue, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        tmp.replace(self._queue_path())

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

    def _base(self, mode: str, run_id: str, run_dir: Path | None = None, workdir: Path | None = None) -> list[str]:
        c = self.config
        cmd = [sys.executable, "-m", "sglab", "run", str(c.factory), "--yes", "--format", "json", "--max-steps", str(c.max_steps)]
        for flag, value in (("--max-cost", c.max_cost), ("--retries", c.retries or None), ("--max-verify-failures", c.max_verify_failures), ("--max-review-rounds", c.max_review_rounds)):
            if value is not None:  # 서버를 시작할 때 정한 운영 안전 한도를 하위 실행에도 그대로 건다(이어하기에서도)
                cmd += [flag, str(value)]
        if mode == "resume":
            cmd += ["--resume", str(run_dir)]
        else:
            cmd += ["--workdir", str(workdir or c.workdir), "--log-dir", str(c.log_dir)]
            if c.model:
                cmd += ["--model", c.model]
            if c.stage_timeout:
                cmd += ["--stage-timeout", str(c.stage_timeout)]
        if mode == "resume":
            cmd += ["--log-dir", str(c.log_dir)]
        return cmd

    def _submit(self, run_id: str, kind: str, cmd: list[str], request: str | None = None) -> None:
        """실행 중인 작업이 없고 대기열이 비었으면 바로 시작하고, 아니면 대기열에 넣는다."""
        item = {"runId": run_id, "kind": kind, "cmd": cmd, "request": request, "queuedAt": datetime.now().isoformat(timespec="seconds")}
        self._queue.append(item)
        self._save_queue()
        self.pump()
