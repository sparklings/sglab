"""`sglab serve`: 실행 기록을 보여 주는 로컬 전용 서버(읽기 API, 대시보드, 웹 UI). docs/decisions.md D38~D40.

루프백 주소에만 묶고 Host 헤더가 로컬이 아니면 거절한다(DNS 리바인딩 방어). 인증이 없으므로 외부에 열지 않는다.
기본은 읽기 전용(GET 만)이다. `jobs`(JobManager)를 주면 실행 제어(POST)가 켜지며, 이때는 시작 때 만든 무작위 토큰,
같은 출처(Origin) 검사, 본문 크기 제한을 모두 통과해야 한다. 표준 라이브러리 `http.server` 만 쓴다.

  GET /api/health
  GET /api/runs[?limit=N]            실행 목록(최신 먼저)
  GET /api/runs/<id>                 요약 + meta + steps + 기록 파일 이름
  GET /api/runs/<id>/logs/<파일>      호출·게이트 기록 하나
  GET /api/gates                     응답을 기다리며 멈춘 게이트
  GET /api/releases                  릴리즈 목록
  GET /api/runs/<id>/progress[?lines=N]  진행 출력의 끝부분
  GET /                              대시보드(HTML),  GET /runs/<id>  실행 상세(HTML)
  POST /api/runs {"request"}, /api/runs/<id>/gate {"answer"}, /api/runs/<id>/resume   (실행 제어, 토큰 필요)
  POST /ui/run, /ui/runs/<id>/gate, /ui/runs/<id>/resume                              (HTML 폼, 토큰 필요)
"""

from __future__ import annotations

import hmac
import json
import os
import threading
import re
import secrets
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from . import ui
from .flow import compute_flow
from .metrics import compute_alerts, compute_metrics
from .connectivity import check_connection, detect_agents_cached
from .changes import run_changes
from .deliverable import GitError
from .jobs import JobBusy, JobError, JobManager
from .release import ReleaseError, cancel_release, latest_version, release_tags
from .preview import PreviewManager
from .runs import _log_files, _read_json, call_index, list_runs, summarize_run
from .settings import Profile, SettingsError, load as load_settings, remove as remove_profile, save as save_settings, upsert, use as use_profile
from .backends import BACKENDS

MAX_BODY = 65536
PLAN_MAX_BODY = 1_048_576  # 계획 문서(SPEC.md)를 폼으로 보내면 한글이 퍼센트 인코딩돼 커진다(D48)
CSP = "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"

LOOPBACK = ("127.0.0.1", "localhost", "::1")
_ID = re.compile(r"^[A-Za-z0-9._-]+$")
_LOG = re.compile(r"^\d+-[A-Za-z0-9_.-]+-(work|gate|decide)\.json$")
_CALL = re.compile(r"^\d+-[A-Za-z0-9_.-]+-(work|decide)\.json$")
_GATE_MSG = re.compile(r"게이트 '([^']+)'\(stage '([^']+)'\)")


def _run_dir(log_dir: Path, run_id: str) -> Path | None:
    if not _ID.match(run_id) or run_id in (".", ".."):
        return None
    d = log_dir / run_id
    return d if (d / "meta.json").is_file() else None


def _changes(log_dir: Path, run_id: str, *, with_diff: bool = True) -> dict | None:
    """실행이 결과물에 만든 변경(P7). 끝난 실행은 결과 커밋까지, 게이트에서 멈춘 실행은 작업 폴더까지. 그 밖은 None."""
    d = _run_dir(log_dir, run_id)
    if d is None:
        return None
    meta, result = _read_json(d / "meta.json"), _read_json(d / "run.json")
    wd = Path(str(meta["workdir"])) if meta.get("workdir") else None
    if wd is None or not (wd / ".git").exists():
        return None
    status = result.get("status")
    commit = (result.get("deliverable") or {}).get("commit") if isinstance(result.get("deliverable"), dict) else None
    if status == "completed" and commit:
        use = commit
    elif status == "gate-pending":
        use = None
    else:
        return None
    try:
        return run_changes(wd, meta.get("baseCommit"), use, with_diff=with_diff)
    except (GitError, OSError):
        return None


def _release_state(version: str, commit: object, tag_map: dict[str, str], latest: str | None) -> str:
    """기록의 릴리즈가 지금 저장소에서 어떤 상태인가: latest(최신, 취소 가능) / released(이전) / canceled(취소됨) / ""(알 수 없음)."""
    if not commit:
        return ""
    if tag_map.get(f"canceled/{version}") == commit:
        return "canceled"
    if tag_map.get(version) == commit:
        return "latest" if version == latest else "released"
    return ""


def _releases(log_dir: Path, workdir: Path | None = None) -> list[dict]:
    out = []
    tag_map = release_tags(workdir) if workdir else {}
    latest = latest_version([t for t in tag_map if not t.startswith("canceled/")]) if tag_map else None
    here = workdir.resolve() if workdir else None
    for r in list_runs(log_dir):
        meta_wd = _read_json(Path(r.log_dir) / "meta.json").get("workdir")
        mine = here is not None and (not meta_wd or Path(str(meta_wd)).resolve() == here)  # 다른 작업 폴더의 릴리즈는 상태를 모른다
        for step in _read_json(Path(r.log_dir) / "run.json").get("steps", []):
            data = (step.get("run") or {}).get("data") if isinstance(step, dict) else None
            if isinstance(data, dict) and data.get("version"):
                item = {**({"project": Path(str(meta_wd)).name} if meta_wd else {}), "version": data["version"], "runId": r.id, "commit": data.get("commit"), "archive": data.get("archive"),
                        "state": _release_state(str(data["version"]), data.get("commit"), tag_map, latest) if mine else ""}
                out.append(item)
    return out


def _gates(log_dir: Path, jobs: JobManager | None = None) -> list[dict]:
    """응답을 기다리며 멈춘 게이트. run.json 의 `pendingGate` 를 쓰고, 없는 옛 기록은 멈춤 메시지에서 뽑는다. 진행 중인 실행은 뺀다."""
    out = []
    busy = jobs.busy_ids() if jobs else set()
    for r in list_runs(log_dir):
        if r.status != "gate-pending" or r.id in busy:
            continue
        result = _read_json(Path(r.log_dir) / "run.json")
        pending = result.get("pendingGate") if isinstance(result.get("pendingGate"), dict) else None
        legacy = result.get("schemaVersion") is None  # 구조화된 pendingGate 가 없던 옛 기록만 멈춤 메시지에서 뽑는다(D61)
        m = _GATE_MSG.search(str(result.get("message", ""))) if legacy and not pending else None
        gate, stage = (pending["gate"], pending["stage"]) if pending else ((m.group(1), m.group(2)) if m else (None, None))
        if gate:
            since = datetime.fromtimestamp((Path(r.log_dir) / "run.json").stat().st_mtime).isoformat(timespec="seconds")
            item = {"runId": r.id, "gate": gate, "stage": stage, "waitingSince": since, "resume": f"sglab run <팩토리> --resume {r.id} --gate-answer {gate}=<응답>"}
            if pending:
                item |= {"prompt": pending.get("prompt", ""), "outputs": pending.get("outputs", "")}
                if pending.get("decisions"):
                    item["decisions"] = pending["decisions"]
            out.append(item)
    return out


def _progress(run_dir: Path, lines: int = 40) -> list[str]:
    try:
        text = (run_dir / "progress.log").read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]


def _listing(log_dir: Path, jobs: JobManager | None, limit: int | None = None) -> list[dict]:
    running = jobs.running_ids() if jobs else set()
    out = []
    for r in list_runs(log_dir, limit):
        item = {**r.to_dict(), "running": r.id in running}
        if item["running"] or r.status == "gate-pending":  # 지금 어느 stage 인지(끝난 실행은 계산하지 않는다)
            item["current"] = compute_flow(Path(r.log_dir), running=item["running"])["current"]
        out.append(item)
    return out


def _projects_view(jobs: JobManager | None) -> dict:
    """결과물 목록 화면·API 용(D69). 목록을 쓰지 않는 모드(옛 단일 작업 폴더)면 enabled 가 false."""
    if jobs is None or not jobs.projects_enabled:
        return {"enabled": False, "current": None, "projects": []}
    return {"enabled": True, "current": jobs.current_project, "projects": jobs.project_list()}


def model_unset(jobs: JobManager | None) -> bool:
    """실행 제어에서 돌릴 모델이 정해지지 않았나(서버 인자도 활성 프로필도 모델이 없음). 제어가 꺼져 있으면 경고할 일이 없다."""
    if jobs is None:
        return False
    if jobs.config.model:
        return False
    try:
        s = load_settings()
        prof = s.profiles.get(s.active)
    except SettingsError:
        return False  # 설정을 못 읽으면 알 수 없다(실행 시 거부된다)
    return not (prof and prof.model)


def settings_view() -> dict:
    """설정 화면·API 용. 키 값은 담지 않고 환경 변수가 설정되어 있는지만 담는다(D52)."""
    s = load_settings()
    return {
        "active": s.active, "backends": sorted(BACKENDS),
        "profiles": [{"name": n, "active": n == s.active, "backend": p.backend, "model": p.model, "baseUrl": p.base_url,
                      "apiKeyEnv": p.api_key_env, "costMode": p.cost_mode, "keyEnvSet": bool(p.api_key_env and os.environ.get(p.api_key_env))}
                     for n, p in s.profiles.items()],
    }


def _change_summary(log_dir: Path, run_id: str) -> dict | None:
    ch = _changes(log_dir, run_id, with_diff=False)
    return {k: ch[k] for k in ("mode", "fileCount", "added", "deleted")} if ch else None


def _detail(log_dir: Path, run_id: str, jobs: JobManager | None) -> dict | None:
    d = _run_dir(log_dir, run_id)
    if d is None:
        return None
    result = _read_json(d / "run.json")
    steps = result.get("steps") if isinstance(result.get("steps"), list) else []
    run_info = result.get("run") if isinstance(result.get("run"), dict) else {}
    return {"run": summarize_run(d).to_dict(), "usage": run_info.get("usage"), "costBasis": run_info.get("costBasis"), "calls": call_index(d), "meta": _read_json(d / "meta.json"), "steps": steps,
            "logs": [p.name for _, _, _, p in _log_files(d)], "running": bool(jobs and jobs.is_running(run_id)),
            "pendingGate": result.get("pendingGate") if isinstance(result.get("pendingGate"), dict) else None, "progress": _progress(d),
            "flow": compute_flow(d, running=bool(jobs and jobs.is_running(run_id))), "plan": jobs.plan_info(run_id) if jobs else None,
            "changeSummary": _change_summary(log_dir, run_id)}


def route(log_dir: Path, target: str, jobs: JobManager | None = None, preview: PreviewManager | None = None) -> tuple[int, object]:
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
        return 200, _listing(log_dir, jobs, limit)
    if rest == ["projects"]:
        return 200, _projects_view(jobs)
    if rest == ["preview"]:
        return 200, preview.status() if preview else {"state": "unsupported", "message": "미리보기가 설정되지 않았습니다."}
    if rest == ["settings"]:
        try:
            return 200, settings_view()
        except SettingsError as err:
            return 500, {"error": str(err)}
    if rest == ["agents"]:
        return 200, detect_agents_cached()
    if rest == ["queue"]:
        return 200, jobs.queue_info() if jobs else []
    if rest == ["gates"]:
        return 200, _gates(log_dir, jobs)
    if rest == ["releases"]:
        return 200, _releases(log_dir, jobs.config.workdir if jobs else None)
    if rest == ["metrics"]:
        runs = _listing(log_dir, jobs)
        return 200, {"metrics": compute_metrics(runs), "alerts": compute_alerts(runs)}
    if len(rest) >= 2 and rest[0] == "runs":
        d = _run_dir(log_dir, rest[1])
        if d is None:
            return 404, {"error": "그런 실행 기록이 없습니다"}
        if len(rest) == 2:
            detail = _detail(log_dir, rest[1], jobs)
            if detail and detail.get("plan"):
                detail["plan"] = {"file": detail["plan"]["file"]}  # 본문은 /plan 으로만 준다
            return 200, detail
        if len(rest) == 3 and rest[2] == "changes":
            ch = _changes(log_dir, rest[1])
            return (200, ch) if ch is not None else (404, {"error": "보여 줄 변경이 없습니다(끝난 실행이거나 게이트에서 멈춘 실행만 볼 수 있습니다)"})
        if len(rest) == 3 and rest[2] == "plan":
            info = jobs.plan_info(rest[1]) if jobs else None
            return (200, info) if info else (404, {"error": "고칠 수 있는 계획 문서가 없습니다"})
        if len(rest) == 3 and rest[2] == "progress":
            try:
                n = min(500, max(1, int(query["lines"][0]))) if "lines" in query else 40
            except ValueError:
                return 400, {"error": "lines 는 정수여야 합니다"}
            return 200, {"lines": _progress(d, n)}
        if len(rest) == 4 and rest[2] == "logs" and _LOG.match(rest[3]) and (d / rest[3]).is_file():
            return 200, _read_json(d / rest[3])
    return 404, {"error": "없는 경로입니다"}


def _redirect_target(run_id: str | None, msg: str | None) -> str:
    base = f"/runs/{run_id}" if run_id else "/"
    return base + (f"?{urlencode({'msg': msg})}" if msg else "")


def make_server(log_dir: Path, host: str = "127.0.0.1", port: int = 3944, *, jobs: JobManager | None = None,
                token: str | None = None, preview: PreviewManager | None = None) -> ThreadingHTTPServer:
    if host not in LOOPBACK:
        raise ValueError(f"루프백 주소({', '.join(LOOPBACK)})에만 열 수 있습니다: {host}")
    secret = token or secrets.token_urlsafe(24)
    control = jobs is not None

    class Handler(BaseHTTPRequestHandler):
        server_version = "sglab"

        def _send(self, code: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, body: object) -> None:
            self._send(code, json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _html(self, code: int, text: str) -> None:
            self._send(code, text.encode("utf-8"), "text/html; charset=utf-8")

        def _local_host(self) -> bool:
            return self.headers.get("Host", "").rsplit(":", 1)[0].strip("[]") in LOOPBACK

        # ---- GET ----
        def do_GET(self) -> None:  # noqa: N802 - http.server 규약
            if not self._local_host():
                return self._json(403, {"error": "로컬 주소로만 접근할 수 있습니다"})
            parts = urlsplit(self.path)
            if parts.path.startswith("/api"):
                code, body = route(log_dir, self.path, jobs, preview)
                return self._json(code, body)
            msg = (parse_qs(parts.query).get("msg") or [None])[0]
            msg = msg[:300] if msg else None
            segs = [unquote(s) for s in parts.path.strip("/").split("/")]
            workdir = str(jobs.config.workdir) if jobs else ""
            if parts.path == "/static/keys.js":
                return self._send(200, ui.KEYS_JS.encode("utf-8"), "application/javascript; charset=utf-8")
            if parts.path == "/":
                runs = _listing(log_dir, jobs)
                return self._html(200, ui.dashboard(runs, _gates(log_dir, jobs), _releases(log_dir, jobs.config.workdir if jobs else None), queue=jobs.queue_info() if jobs else [], control=control, token=secret if control else "",
                                                    workdir=workdir, msg=msg, preview=preview.status() if preview else None, model_unset=model_unset(jobs),
                                                    projects=_projects_view(jobs) if jobs else None))
            if len(segs) == 3 and segs[0] == "runs" and segs[2] == "changes":
                ch = _changes(log_dir, segs[1])
                if ch is not None:
                    return self._html(200, ui.changes_page(segs[1], ch, control=control))
            if len(segs) == 2 and segs[0] == "runs":
                detail = _detail(log_dir, segs[1], jobs)
                if detail is not None:
                    return self._html(200, ui.run_page(detail, control=control, token=secret if control else "", msg=msg))
                d = log_dir / segs[1]
                if _ID.match(segs[1]) and segs[1] not in (".", "..") and d.is_dir() and not (d / "meta.json").exists():
                    position = next((q["position"] for q in (jobs.queue_info() if jobs else []) if q["runId"] == segs[1]), None)
                    return self._html(200, ui.startup_failure_page(segs[1], _progress(d), control=control, queue_position=position, token=secret if control else ""))
            if segs == ["settings"]:
                try:
                    view = settings_view()
                except SettingsError as err:
                    return self._html(200, ui.settings_page({"profiles": [], "backends": sorted(BACKENDS)}, detect_agents_cached(), control=control, token=secret if control else "", msg=str(err)))
                want = (parse_qs(parts.query).get("edit") or [""])[0]
                edit = next((p for p in view["profiles"] if p["name"] == want), None)
                return self._html(200, ui.settings_page(view, detect_agents_cached(), control=control, token=secret if control else "", msg=msg, edit=edit))
            if len(segs) == 4 and segs[0] == "runs" and segs[2] == "calls" and _ID.match(segs[1]) and _CALL.match(segs[3]):
                d = _run_dir(log_dir, segs[1])
                if d is not None and (d / segs[3]).is_file():
                    return self._html(200, ui.call_page(segs[1], segs[3], _read_json(d / segs[3]), control=control))
            return self._html(404, ui.not_found_page(control))

        # ---- POST ----
        def _drain(self) -> None:
            """거절할 요청의 본문을 일부 비워, 보내던 쪽이 연결 오류 대신 응답(403 등)을 받게 한다."""
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = 0
            if n > 0:
                self.rfile.read(min(n, 1_000_000))
            self.close_connection = True

        def do_POST(self) -> None:  # noqa: N802
            if not self._local_host():
                self._drain()
                return self._json(403, {"error": "로컬 주소로만 접근할 수 있습니다"})
            if jobs is None:
                self._drain()
                return self._json(403, {"error": "실행 제어가 꺼져 있습니다(sglab serve --control 로 시작하세요)"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            limit = PLAN_MAX_BODY if urlsplit(self.path).path.rstrip("/").endswith(("/plan", "/preview/run")) else MAX_BODY
            if length < 0 or length > limit:
                if length > 0:
                    self.rfile.read(min(length, 1_000_000))  # 보내던 쪽이 연결 오류를 보지 않게 일부를 비우고 닫는다
                self.close_connection = True
                return self._json(413, {"error": f"본문이 너무 큽니다({limit}바이트 이하)"})
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host", ""):
                self._drain()
                return self._json(403, {"error": "다른 출처의 요청입니다"})
            try:
                raw = self.rfile.read(length).decode("utf-8") if length else ""
            except UnicodeDecodeError:  # 깨진 글자를 조용히 바꾸지 않고 거절한다(에이전트 요청이 망가지는 것을 막는다)
                return self._json(400, {"error": "본문은 UTF-8 이어야 합니다"})
            is_json = self.headers.get("Content-Type", "").startswith("application/json")
            if is_json:
                try:
                    data = json.loads(raw or "{}")
                except ValueError:
                    data = None
                if not isinstance(data, dict):
                    return self._json(400, {"error": "JSON 객체가 필요합니다"})
            else:
                try:
                    data = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True, errors="strict").items()}
                except UnicodeDecodeError:  # 퍼센트 인코딩된 값이 UTF-8 이 아니면(예: cp949) 글자를 바꾸지 않고 거절한다
                    return self._json(400, {"error": "본문은 UTF-8 이어야 합니다"})
            given = self.headers.get("X-Sglab-Token") or str(data.get("token") or "")
            if not hmac.compare_digest(given.encode("utf-8"), secret.encode("utf-8")):
                return self._json(403, {"error": "토큰이 없거나 틀립니다"})
            segs = [unquote(s) for s in urlsplit(self.path).path.strip("/").split("/")]
            self._dispatch(segs, data)

        def _dispatch(self, segs: list[str], data: dict) -> None:
            assert jobs is not None
            run_id: str | None = None
            try:
                if len(segs) == 3 and segs[0] in ("api", "ui") and segs[1] == "release" and segs[2] == "cancel":  # 최신 릴리즈 취소(D64)
                    if jobs.busy_ids():
                        raise JobBusy("실행 중이거나 대기 중인 요청이 있어 작업 폴더를 바꿀 수 없습니다. 끝난 뒤 다시 시도하세요.")
                    if str(data.get("confirm", "")).strip().lower() not in ("yes", "true", "1", "on"):
                        raise JobError("릴리즈를 취소하려면 확인(confirm)이 필요합니다.")
                    try:
                        out = cancel_release(jobs.config.workdir, str(data.get("version") or "").strip() or None)
                    except (ReleaseError, GitError) as err:
                        raise JobError(str(err)) from err
                    if segs[0] == "api":
                        return self._json(200, out)
                    return self._see_other(_redirect_target(None, f"릴리즈 {out['version']} 을 취소했습니다(태그는 {out['tag']} 로 옮겼고 되돌림 커밋을 남겼습니다)."))
                if len(segs) == 3 and segs[0] in ("api", "ui") and segs[1] == "projects" and segs[2] in ("select", "create"):  # 결과물 고르기·만들기(D69)
                    if preview is not None and preview.status().get("state") in ("running", "starting"):
                        raise JobError("결과물 서버가 켜져 있습니다. 먼저 끝낸 뒤 결과물을 바꾸세요.")
                    name = str(data.get("name", ""))
                    jobs.select_project(name) if segs[2] == "select" else jobs.create_project(name)
                    if preview is not None:
                        preview.workdir = jobs.config.workdir
                    if segs[0] == "api":
                        return self._json(200, _projects_view(jobs))
                    return self._see_other(_redirect_target(None, f"결과물 {name.strip()} 을 {'고릅니다' if segs[2] == 'select' else '만들고 고릅니다'}."))
                if len(segs) == 3 and segs[0] in ("api", "ui") and segs[1] == "preview" and segs[2] == "run":  # CLI 결과물 한 번 실행(D63)
                    if preview is None:
                        raise JobError("미리보기가 설정되지 않았습니다.")
                    result = preview.run_cli(str(data.get("args", "")), str(data.get("stdin", "")))
                    if segs[0] == "api":
                        return self._json(200, result)
                    return self._html(200, ui.cli_result_page(result, str(data.get("args", "")), str(data.get("stdin", "")), token=secret, status=preview.status()))
                if len(segs) == 3 and segs[0] in ("api", "ui") and segs[1] == "preview" and segs[2] in ("start", "stop"):
                    if preview is None:
                        raise JobError("미리보기가 설정되지 않았습니다.")
                    preview.start() if segs[2] == "start" else preview.stop()
                    return self._json(202, preview.status()) if segs[0] == "api" else self._see_other(_redirect_target(None, "결과물 서버를 시작합니다." if segs[2] == "start" else "결과물 서버를 끝냈습니다."))
                if len(segs) == 3 and segs[:2] == ["ui", "settings"] and segs[2] in ("save", "use", "delete", "test"):
                    return self._settings_action(segs[2], data)
                if segs == ["api", "runs"] or segs == ["ui", "run"]:
                    run_id = jobs.start(str(data.get("request", "")), project=str(data.get("project") or "") or None)
                    queued = any(q["runId"] == run_id for q in jobs.queue_info())
                    return self._json(201, {"id": run_id, "queued": queued}) if segs[0] == "api" else self._see_other(_redirect_target(run_id, None))
                if len(segs) == 4 and segs[0] in ("api", "ui") and segs[1] in ("runs",) and segs[3] in ("gate", "resume", "cancel", "plan"):
                    run_id = segs[2]
                    if segs[3] == "gate":
                        answer = str(data.get("answer", ""))
                        if answer.strip() and data.get("prefix") == "revise: ":  # 수정 요청 폼(허용한 접두어만)
                            answer = "revise: " + answer.strip()
                        jobs.answer_gate(run_id, answer)
                    elif segs[3] == "plan":
                        jobs.edit_plan(run_id, str(data.get("content", "")))
                    elif segs[3] == "cancel":
                        how = jobs.cancel(run_id)
                        if segs[0] == "api":
                            return self._json(202, {"id": run_id, "result": how})
                        return self._see_other(_redirect_target(run_id, "실행을 중단했습니다. 이어하기로 되살릴 수 있습니다.") if how == "stopped"
                                               else _redirect_target(None, "대기열에서 뺐습니다."))
                    else:
                        jobs.resume(run_id)
                    return self._json(202, {"id": run_id}) if segs[0] == "api" else self._see_other(_redirect_target(run_id, None))
            except JobError as err:
                if segs[0] == "api":
                    return self._json(409 if isinstance(err, JobBusy) else 400, {"error": str(err)})
                exists = run_id is not None and (log_dir / run_id / "meta.json").is_file() and _ID.match(run_id)
                return self._see_other(_redirect_target(run_id if exists else None, str(err)))
            self._json(404, {"error": "없는 경로입니다"})

        def _settings_action(self, action: str, data: dict) -> None:
            """설정 변경·연결 시험(UI 전용, 토큰 확인을 지난 요청만 온다). 키 값은 받지도 쓰지도 않는다."""
            def back(message: str) -> None:
                self._see_other("/settings?" + urlencode({"msg": message[:300]}))
            try:
                s = load_settings()
                name = str(data.get("name", "")).strip()
                if action == "save":
                    upsert(s, Profile(name=name, backend=str(data.get("backend") or "claude"), model=str(data.get("model") or "").strip() or None,
                                      base_url=str(data.get("baseUrl") or "").strip() or None, api_key_env=str(data.get("apiKeyEnv") or "").strip() or None,
                                      cost_mode=str(data.get("costMode") or "reported")))
                    save_settings(s)
                    return back(f"프로필 '{name}' 을(를) 저장했습니다.")
                if action == "use":
                    use_profile(s, name)
                    save_settings(s)
                    return back(f"'{name}' 프로필을 사용합니다. 다음 실행부터 적용됩니다.")
                if action == "delete":
                    remove_profile(s, name)
                    save_settings(s)
                    return back(f"프로필 '{name}' 을(를) 지웠습니다.")
                if name not in s.profiles:
                    raise SettingsError(f"없는 프로필입니다: {name}")
                result = check_connection(s.profiles[name], os.environ)
                return self._html(200, ui.settings_page(settings_view(), detect_agents_cached(), control=True, token=secret, test={"name": name, "result": result}))
            except SettingsError as err:
                back(str(err))

        def _see_other(self, location: str) -> None:
            self._send(303, b"", "text/plain; charset=utf-8", {"Location": location})

        def _not_allowed(self) -> None:
            self._json(405, {"error": "지원하지 않는 메서드입니다(GET, POST 만)"})

        do_PUT = do_DELETE = do_PATCH = _not_allowed  # noqa: N815

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - 표준 출력으로 요청 로그를 흘리지 않는다
            pass

    server = ThreadingHTTPServer((host, port), Handler)
    server.token = secret  # type: ignore[attr-defined]
    stop = threading.Event()
    if jobs is not None:
        jobs.pump()  # 이전 서버가 남긴 대기열이 있으면 바로 이어서 시작한다

        def pump_loop() -> None:
            while not stop.wait(1.0):
                try:
                    jobs.pump()
                except Exception:  # noqa: BLE001 - 시작 실패(launcher 오류)가 서버를 죽이지 않게 한다
                    pass

        threading.Thread(target=pump_loop, daemon=True, name="sglab-queue").start()
    close = server.server_close

    def close_all() -> None:
        stop.set()
        if preview is not None:
            preview.close()  # 우리가 띄운 결과물 서버를 남기지 않는다
        close()

    server.server_close = close_all  # type: ignore[method-assign]
    return server
