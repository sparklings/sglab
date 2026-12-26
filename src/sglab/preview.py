"""작업 폴더(workspace)의 결과물을 포트 4000 에서 띄워 보는 미리보기. docs/decisions.md D44.

사람이 대시보드의 버튼(토큰 필요)으로만 시작·종료한다. 에이전트에게는 서버 실행 권한을 주지 않는다(D34, D35).
루프백(127.0.0.1)에만 열고, sglab 이 띄운 프로세스만 끝낸다(포트를 다른 프로그램이 쓰고 있으면 건드리지 않는다).
지금 알고 있는 결과물 형태는 `create_app` 이 있는 Flask 앱뿐이다. 그 밖의 결과물은 `unsupported` 로 보여 주고 실행하지 않는다.
"""

from __future__ import annotations

import locale
import os
import shlex
import socket
import subprocess
import threading
from pathlib import Path
from typing import Callable

from .jobs import JobError, kill_tree  # noqa: F401 - 끝내는 방식은 jobs 와 같다
from .verify import entry_script

DEFAULT_PORT = 4000
HOST = "127.0.0.1"
CLI_TIMEOUT_S = 15.0
CLI_OUTPUT_CAP = 20_000  # 표준 출력·오류 각각의 글자 수 상한
CLI_ARGS_MAX, CLI_STDIN_MAX = 2000, 20_000


class PreviewError(JobError):
    """미리보기를 시작·종료할 수 없다(HTTP 400)."""


def port_open(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=0.3):
            return True
    except OSError:
        return False


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode(locale.getpreferredencoding(False), errors="replace")


def _cap(text: str) -> tuple[str, bool]:
    text = text.replace("\r\n", "\n")
    return (text, False) if len(text) <= CLI_OUTPUT_CAP else (text[:CLI_OUTPUT_CAP] + "\n…(출력이 길어 잘렸습니다)", True)


def default_cli_command(script: Path, args: list[str]) -> list[str]:
    return ["uv", "run", "python", script.name, *args]


def launch_preview(cmd: list[str], cwd: Path, log_path: Path | None) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}  # sglab 의 가상환경이 결과물 실행에 섞이지 않게 한다
    log = open(log_path, "ab") if log_path else subprocess.DEVNULL  # noqa: SIM115 - 하위 프로세스가 끝날 때까지 열어 둔다
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        return subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=flags)
    finally:
        if log_path:
            log.close()  # 자식이 핸들을 이미 물려받았다


class PreviewManager:
    def __init__(self, workdir: Path, port: int = DEFAULT_PORT, *, launcher: Callable = launch_preview, killer: Callable = kill_tree,
                 probe: Callable[[int], bool] = port_open, log_path: Path | None = None,
                 cli_command: Callable[[Path, list[str]], list[str]] = default_cli_command, cli_timeout: float = CLI_TIMEOUT_S) -> None:
        self.workdir = Path(workdir)
        self._cli_command, self._cli_timeout = cli_command, cli_timeout
        self._cli_lock = threading.Lock()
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

    def kind(self) -> str | None:
        """결과물 종류: `flask`(서버로 띄운다), `cli`(인자를 넣어 한 번 실행해 본다), 알 수 없으면 None."""
        if self.command() is not None:
            return "flask"
        return "cli" if self.workdir.is_dir() and entry_script(self.workdir) is not None else None

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def status(self) -> dict:
        kind = self.kind()
        if kind == "cli":
            script = entry_script(self.workdir)
            return {"state": "cli", "kind": "cli", "script": script.name if script else "", "port": self.port, "url": self.url, "canStart": False,
                    "message": "서버가 아니라 명령줄 도구입니다. 인자와 표준입력을 넣어 한 번 실행해 볼 수 있습니다."}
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
        return {"state": state, "kind": kind or "", "port": self.port, "url": self.url, "message": message, "canStart": state in ("stopped", "failed")}

    def start(self) -> None:
        with self._lock:
            state = self.status()["state"]
            if state in ("running", "starting"):
                return
            if state == "external":
                raise PreviewError(f"포트 {self.port} 을 이미 다른 프로그램이 쓰고 있어 시작하지 않습니다.")
            if state == "cli":
                raise PreviewError("명령줄 도구는 서버로 띄우지 않습니다. 인자를 넣어 한 번 실행해 보세요.")
            cmd = self.command()
            if cmd is None:
                raise PreviewError("작업 폴더에서 실행할 수 있는 결과물(app.py 의 create_app)을 찾지 못했습니다.")
            try:
                self._proc = self._launcher(cmd, self.workdir, self.log_path)
            except OSError as err:
                self._proc = None
                raise PreviewError(f"결과물 서버를 시작하지 못했습니다: {err}") from err

    def run_cli(self, args_text: str, stdin_text: str = "") -> dict:
        """CLI 결과물을 한 번 실행한다(D63). 셸을 거치지 않고(`shlex` 로 나눈 인자 목록), 작업 폴더에서 시간 제한 안에, 출력은 길이를 제한한다.
        사람이 토큰이 필요한 화면에서만 부른다. 인자는 사용자가 터미널에서 치는 것과 같은 권한으로 실행된다."""
        script = entry_script(self.workdir) if self.workdir.is_dir() else None
        if script is None:
            raise PreviewError("작업 폴더에서 실행해 볼 명령줄 도구(진입 스크립트 하나)를 찾지 못했습니다.")
        if len(args_text) > CLI_ARGS_MAX or len(stdin_text) > CLI_STDIN_MAX:
            raise PreviewError(f"인자는 {CLI_ARGS_MAX}자, 표준입력은 {CLI_STDIN_MAX}자까지 넣을 수 있습니다.")
        try:
            args = shlex.split(args_text)
        except ValueError as err:
            raise PreviewError(f"인자를 해석하지 못했습니다(따옴표가 맞지 않습니다): {err}") from err
        if not self._cli_lock.acquire(blocking=False):
            raise PreviewError("이미 실행 중인 명령이 있습니다. 끝난 뒤 다시 시도하세요.")
        try:
            cmd = self._cli_command(script, args)
            env = {**{k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            shown = "python " + shlex.join([script.name, *args])
            try:
                proc = subprocess.Popen(cmd, cwd=self.workdir, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
            except OSError as err:
                raise PreviewError(f"명령을 시작하지 못했습니다: {err}") from err
            timed_out = False
            try:
                out_b, err_b = proc.communicate(stdin_text.encode("utf-8"), timeout=self._cli_timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                kill_tree(proc)
                try:
                    out_b, err_b = proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    out_b, err_b = b"", b""
            out, cut1 = _cap(_decode(out_b or b""))
            err, cut2 = _cap(_decode(err_b or b""))
            return {"command": shown, "exitCode": None if timed_out else proc.returncode, "stdout": out, "stderr": err,
                    "timedOut": timed_out, "truncated": cut1 or cut2, "timeoutSec": self._cli_timeout}
        finally:
            self._cli_lock.release()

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
