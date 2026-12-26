"""서버를 띄운 점검(verify 의 "서버 점검"). docs/decisions.md D62.

sglab 이 결과물(Flask 앱)을 **임의의 빈 포트, 127.0.0.1 에만** 임시 DB 로 띄우고, GET 경로들이 서버 오류(5xx)·연결 실패 없이
응답하는지 본 뒤 **프로세스 트리째 끝낸다**(성공·실패·타임아웃 모두). 에이전트는 이 점검을 부를 수 없다(verify 는 sglab 이 직접 실행하는 stage).
"""

from __future__ import annotations

import json
import locale
import os
import re
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from .jobs import kill_tree
from .preview import HOST, launch_preview
from .verify import Check

SERVE_SCRIPT = Path(__file__).with_name("serve_deliverable.py")
_READY = re.compile(r"^SMOKE-READY (.*)$", re.M)
MAX_ROUTES = 30


def free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # 리다이렉트를 따라가지 않는다(외부 주소로 나가지 않게)
        return None


def http_get(url: str, timeout: float) -> int | str:
    """GET 한 번. 상태 코드를 돌려주고, 연결 실패는 문자열(예외를 던지지 않는다). 3xx 는 따라가지 않는다."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(url, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as err:
        return err.code
    except (urllib.error.URLError, OSError, ValueError) as err:
        return f"연결 실패({type(err).__name__})"


def default_command(workdir: Path) -> Callable[[int], list[str]]:
    return lambda port: ["uv", "run", "--project", str(workdir), "python", str(SERVE_SCRIPT), str(workdir), str(port)]


def _read(path: Path) -> str:
    """하위 프로세스 출력. UTF-8 이 아니면(Windows 콘솔 코드 페이지) 로컬 인코딩으로 다시 읽는다."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode(locale.getpreferredencoding(False), errors="replace")


def _tail(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-1][:200] if lines else ""


def smoke_server(
    workdir: Path, *, command: Callable[[int], list[str]] | None = None, startup_timeout: float = 60.0, request_timeout: float = 5.0,
    max_routes: int = MAX_ROUTES, launcher: Callable = launch_preview, killer: Callable = kill_tree,
    getter: Callable[[str, float], int | str] = http_get, port_fn: Callable[[], int] = free_port,
    scenarios: list[dict] | None = None, scenario_runner: Callable[[str, list[dict]], list[dict]] | None = None,
) -> Check:
    workdir = Path(workdir).resolve()
    port = port_fn()
    cmd = (command or default_command(workdir))(port)
    fd, log_name = tempfile.mkstemp(prefix="sglab-smoke-", suffix=".log")
    log = Path(log_name)
    os.close(fd)
    proc = None
    try:
        try:
            proc = launcher(cmd, workdir, log)
        except OSError as err:
            return Check("서버 점검", False, f"서버를 시작하지 못했습니다: {err}")
        deadline = time.monotonic() + startup_timeout
        routes = None
        while time.monotonic() < deadline:
            text = _read(log)
            m = _READY.search(text)
            if m:
                try:
                    routes = json.loads(m.group(1))
                except ValueError:
                    routes = ["/"]
                break
            if proc.poll() is not None:
                return Check("서버 점검", False, f"서버가 시작되지 않았습니다(종료 코드 {proc.poll()}): {_tail(text)}")
            time.sleep(0.25)
        if routes is None:
            return Check("서버 점검", False, f"서버가 {startup_timeout:g}초 안에 준비되지 않았습니다: {_tail(_read(log))}")
        paths = (["/"] + [p for p in routes if p != "/"])[:max_routes]
        failures = []
        for path in paths:
            status = getter(f"http://{HOST}:{port}{path}", request_timeout)
            if not isinstance(status, int) or status >= 500:
                failures.append(f"{path} → {status}")
        if failures:
            return Check("서버 점검", False, "; ".join(failures[:5]) + (f" 외 {len(failures) - 5}개" if len(failures) > 5 else ""))
        ok = Check("서버 점검", True, f"{len(paths)}개 경로 GET 정상 응답(5xx 없음, 포트 {port})")
        if scenarios:  # 같은 서버에서 스펙의 확인 시나리오를 실행한다(D71)
            from . import scenarios as sc
            results = (scenario_runner or sc.run_http)(f"http://{HOST}:{port}", scenarios)
            res = sc.to_check(results)
            if res is not None:
                ok.extra.append(res)
        return ok
    finally:
        if proc is not None:
            try:
                killer(proc)
            except Exception:  # noqa: BLE001 - 정리 실패가 점검 결과를 덮지 않게 한다
                pass
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
        log.unlink(missing_ok=True)
