"""작업 폴더(workspace)의 결과물을 포트 4000 에서 띄워 보는 미리보기. docs/decisions.md D44.

사람이 대시보드의 버튼(토큰 필요)으로만 시작·종료한다. 에이전트에게는 서버 실행 권한을 주지 않는다(D34, D35).
루프백(127.0.0.1)에만 열고, sglab 이 띄운 프로세스만 끝낸다(포트를 다른 프로그램이 쓰고 있으면 건드리지 않는다).
지금 알고 있는 결과물 형태는 `create_app` 이 있는 Flask 앱뿐이다. 그 밖의 결과물은 `unsupported` 로 보여 주고 실행하지 않는다.
"""

from __future__ import annotations

import os
import socket
import subprocess
import threading
from pathlib import Path
from typing import Callable

from .jobs import JobError

DEFAULT_PORT = 4000
HOST = "127.0.0.1"


class PreviewError(JobError):
    """미리보기를 시작·종료할 수 없다(HTTP 400)."""


def port_open(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=0.3):
            return True
    except OSError:
        return False


def launch_preview(cmd: list[str], cwd: Path, log_path: Path | None) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}  # sglab 의 가상환경이 결과물 실행에 섞이지 않게 한다
    log = open(log_path, "ab") if log_path else subprocess.DEVNULL  # noqa: SIM115 - 하위 프로세스가 끝날 때까지 열어 둔다
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        return subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags)
    finally:
        if log_path:
            log.close()  # 자식이 핸들을 이미 물려받았다


def kill_tree(proc: subprocess.Popen) -> None:
    """`uv run` 은 자식 프로세스(flask)를 따로 띄우므로 트리째 끝낸다."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
    else:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


class PreviewManager:
    def __init__(self, workdir: Path, port: int = DEFAULT_PORT, *, launcher: Callable = launch_preview, killer: Callable = kill_tree,
                 probe: Callable[[int], bool] = port_open, log_path: Path | None = None) -> None:
        self.workdir = Path(workdir)
        self.port = port
        self._launcher, self._killer, self._probe, self.log_path = launcher, killer, probe, log_path
        self._proc = None
        self._lock = threading.Lock()

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}/"

    def command(self) -> list[str] | None:
        app = self.workdir / "app.py"
        try:
            text = app.read_text(encoding="utf-8")
        except OSError:
            return None
        if "create_app" not in text:
            return None
        return ["uv", "run", "flask", "--app", "app", "run", "--host", HOST, "--port", str(self.port)]

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def status(self) -> dict:
        alive, is_open = self._alive(), self._probe(self.port)
        message = ""
        if alive and is_open:
            state = "running"
        elif alive:
            state = "starting"
        elif is_open:
            state = "external"
            message = f"포트 {self.port} 을 다른 프로그램이 쓰고 있습니다(sglab 이 띄운 것이 아닙니다)."
        elif self._proc is not None:
            state = "failed"
            message = f"결과물 서버가 종료 코드 {self._proc.poll()} 로 끝났습니다. 로그: {self.log_path or '없음'}"
        elif self.command() is None:
            state = "unsupported"
            message = "작업 폴더에서 실행할 수 있는 결과물(app.py 의 create_app)을 찾지 못했습니다."
        else:
            state = "stopped"
        return {"state": state, "port": self.port, "url": self.url, "message": message, "canStart": state in ("stopped", "failed")}

    def start(self) -> None:
        with self._lock:
            state = self.status()["state"]
            if state in ("running", "starting"):
                return
            if state == "external":
                raise PreviewError(f"포트 {self.port} 을 이미 다른 프로그램이 쓰고 있어 시작하지 않습니다.")
            cmd = self.command()
            if cmd is None:
                raise PreviewError("작업 폴더에서 실행할 수 있는 결과물(app.py 의 create_app)을 찾지 못했습니다.")
            try:
                self._proc = self._launcher(cmd, self.workdir, self.log_path)
            except OSError as err:
                self._proc = None
                raise PreviewError(f"결과물 서버를 시작하지 못했습니다: {err}") from err

    def stop(self) -> None:
        with self._lock:
            if self._alive():
                self._killer(self._proc)
                self._proc = None
                return
            if self.status()["state"] == "external":
                raise PreviewError(f"포트 {self.port} 의 프로그램은 sglab 이 띄운 것이 아니라 끝내지 않습니다.")
            self._proc = None

    def close(self) -> None:
        try:
            self.stop()
        except PreviewError:
            pass
