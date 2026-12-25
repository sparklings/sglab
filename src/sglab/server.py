"""`sglab serve`: 실행 기록을 읽어 보여 주는 로컬 전용 읽기 API. docs/decisions.md D38.

GET 만 받고(쓰기 없음), 루프백 주소에만 묶으며, Host 헤더가 로컬이 아니면 거절한다(DNS 리바인딩 방어).
인증이 없으므로 외부에 열지 않는다. 표준 라이브러리 `http.server` 만 쓴다.

  GET /api/health
  GET /api/runs[?limit=N]            실행 목록(최신 먼저)
  GET /api/runs/<id>                 요약 + meta + steps + 기록 파일 이름
  GET /api/runs/<id>/logs/<파일>      호출·게이트 기록 하나
  GET /api/gates                     응답을 기다리며 멈춘 게이트
  GET /api/releases                  릴리즈 목록
"""

from __future__ import annotations

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit, parse_qs

from .runs import _log_files, _read_json, list_runs, summarize_run

LOOPBACK = ("127.0.0.1", "localhost", "::1")
_ID = re.compile(r"^[A-Za-z0-9._-]+$")
_LOG = re.compile(r"^\d+-[A-Za-z0-9_.-]+-(work|gate|decide)\.json$")
_GATE_MSG = re.compile(r"게이트 '([^']+)'\(stage '([^']+)'\)")


def _run_dir(log_dir: Path, run_id: str) -> Path | None:
    if not _ID.match(run_id) or run_id in (".", ".."):
        return None
    d = log_dir / run_id
    return d if (d / "meta.json").is_file() else None


def _releases(log_dir: Path) -> list[dict]:
    out = []
    for r in list_runs(log_dir):
        for step in _read_json(Path(r.log_dir) / "run.json").get("steps", []):
            data = (step.get("run") or {}).get("data") if isinstance(step, dict) else None
            if isinstance(data, dict) and data.get("version"):
                out.append({"version": data["version"], "runId": r.id, "commit": data.get("commit"), "archive": data.get("archive")})
    return out


def _gates(log_dir: Path) -> list[dict]:
    out = []
    for r in list_runs(log_dir):
        if r.status != "gate-pending":
            continue
        m = _GATE_MSG.search(str(_read_json(Path(r.log_dir) / "run.json").get("message", "")))
        if m:
            out.append({"runId": r.id, "gate": m.group(1), "stage": m.group(2),
                        "resume": f"sglab run <팩토리> --resume {r.id} --gate-answer {m.group(1)}=<응답>"})
    return out


def route(log_dir: Path, target: str) -> tuple[int, object]:
    """요청 경로(쿼리 포함)를 (상태 코드, JSON 값)으로 바꾼다. HTTP 와 무관해 그대로 시험할 수 있다."""
    parts = urlsplit(target)
    segs = [unquote(s) for s in parts.path.strip("/").split("/")]
    query = parse_qs(parts.query)
    if segs[:1] != ["api"]:
        return 404, {"error": "없는 경로입니다"}
    rest = segs[1:]
    if rest == ["health"]:
        return 200, {"ok": True}
    if rest == ["runs"]:
        try:
            limit = int(query["limit"][0]) if "limit" in query else None
        except ValueError:
            return 400, {"error": "limit 은 정수여야 합니다"}
        if limit is not None and limit < 1:
            return 400, {"error": "limit 은 1 이상이어야 합니다"}
        return 200, [r.to_dict() for r in list_runs(log_dir, limit)]
    if rest == ["gates"]:
        return 200, _gates(log_dir)
    if rest == ["releases"]:
        return 200, _releases(log_dir)
    if len(rest) >= 2 and rest[0] == "runs":
        d = _run_dir(log_dir, rest[1])
        if d is None:
            return 404, {"error": "그런 실행 기록이 없습니다"}
        if len(rest) == 2:
            result = _read_json(d / "run.json")
            steps = result.get("steps") if isinstance(result.get("steps"), list) else []
            return 200, {"run": summarize_run(d).to_dict(), "meta": _read_json(d / "meta.json"), "steps": steps,
                         "logs": [p.name for _, _, _, p in _log_files(d)]}
        if len(rest) == 4 and rest[2] == "logs" and _LOG.match(rest[3]) and (d / rest[3]).is_file():
            return 200, _read_json(d / rest[3])
    return 404, {"error": "없는 경로입니다"}


def make_server(log_dir: Path, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    if host not in LOOPBACK:
        raise ValueError(f"루프백 주소({', '.join(LOOPBACK)})에만 열 수 있습니다: {host}")

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: object) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - http.server 규약
            if self.headers.get("Host", "").rsplit(":", 1)[0].strip("[]") not in LOOPBACK:
                return self._send(403, {"error": "로컬 주소로만 접근할 수 있습니다"})
            code, body = route(log_dir, self.path)
            self._send(code, body)

        def _not_allowed(self) -> None:
            self._send(405, {"error": "읽기 전용입니다(GET 만 허용)"})

        do_POST = do_PUT = do_DELETE = do_PATCH = _not_allowed  # noqa: N815

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - 표준 출력으로 요청 로그를 흘리지 않는다
            pass

    return ThreadingHTTPServer((host, port), Handler)
