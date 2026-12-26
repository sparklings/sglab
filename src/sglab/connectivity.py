"""설치된 코딩 에이전트 감지와 호환 서버 연결 시험. (docs/decisions.md D52)

- `detect_agents`: PATH 에서 알려진 코딩 에이전트를 찾고 `--version` 을 시간 제한을 두고 읽는다. 지원 여부(`supported`)는
  `backends.BACKENDS` 에 있는지로 정한다(감지됐다고 sglab 이 실행할 수 있는 것은 아니다).
- `check_connection`: 프로필의 호환 서버에 `GET /v1/models`(와 있으면 `/v1/usage`)를 보낸다. 키는 Authorization 헤더로만 쓰고 결과에 담지 않는다.
  잔여량은 서버가 상한(`requestCap`·`tokenCap`)을 줄 때만 계산한다. 주지 않으면 "알 수 없음"이다(추측하지 않는다).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor

from .backends import BACKENDS
from .settings import Profile

KNOWN_AGENTS: dict[str, tuple[str, ...]] = {n: (n,) for n in ("claude", "opencode", "gemini", "codex", "aider")}
_MAX_BODY = 4_000_000


def _version(cmd: tuple[str, ...], timeout: float) -> str | None:
    exe = shutil.which(cmd[0])
    if exe is None:
        return None
    try:
        out = subprocess.run([exe, *cmd[1:], "--version"], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (subprocess.TimeoutExpired, OSError):
        return None
    text = (out.stdout or out.stderr).decode("utf-8", errors="replace").strip()
    return text.splitlines()[0][:80] if text else None


def detect_agents(commands: Mapping[str, tuple[str, ...]] | None = None, timeout: float = 5.0) -> list[dict]:
    cmds = dict(commands or KNOWN_AGENTS)

    def one(name: str) -> dict:
        cmd = cmds[name]
        installed = shutil.which(cmd[0]) is not None
        return {"name": name, "installed": installed, "version": _version(cmd, timeout) if installed else None, "supported": name in BACKENDS}

    with ThreadPoolExecutor(max_workers=max(1, len(cmds))) as pool:
        return list(pool.map(one, cmds))


_cache: dict = {"at": 0.0, "value": []}
_cache_lock = threading.Lock()


def detect_agents_cached(ttl: float = 60.0) -> list[dict]:
    """설정 화면을 열 때마다 `--version` 을 부르지 않도록 잠깐 기억한다."""
    with _cache_lock:
        if time.monotonic() - _cache["at"] > ttl or not _cache["value"]:
            _cache["value"], _cache["at"] = detect_agents(), time.monotonic()
        return list(_cache["value"])


def openai_base(base_url: str) -> str:
    root = base_url.rstrip("/")
    return root if root.endswith("/v1") else root + "/v1"


def _get(url: str, key: str, timeout: float) -> tuple[int, object]:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read(_MAX_BODY).decode("utf-8", errors="replace") or "null")
    except urllib.error.HTTPError as err:
        return err.code, None


def _usage(data: object) -> dict | None:
    if not isinstance(data, dict):
        return None
    tokens, reqs = data.get("tokens"), data.get("requests")
    tcap, rcap = data.get("tokenCap"), data.get("requestCap")
    remaining = None
    if isinstance(tcap, int) and isinstance(tokens, int) and isinstance(rcap, int) and isinstance(reqs, int):
        remaining = {"tokens": tcap - tokens, "requests": rcap - reqs}
    plats = [{"platform": str(p.get("platform")), "requests": p.get("requests"), "tokens": p.get("tokens")}
             for p in (data.get("byPlatform") or [])[:8] if isinstance(p, dict)]
    return {"month": data.get("month"), "resetsAt": data.get("resetsAt"), "requests": reqs, "tokens": tokens, "remaining": remaining,
            "byPlatform": plats,
            "note": "서버가 상한(requestCap·tokenCap)을 알려 주지 않아 잔여량은 알 수 없습니다. 이번 달 누계만 보입니다." if remaining is None
            else "서버가 알려 준 상한에서 누계를 뺀 값입니다."}


def check_connection(profile: Profile, environ: Mapping[str, str], timeout: float = 8.0) -> dict:
    if not profile.base_url:
        cmd = KNOWN_AGENTS.get(profile.backend, (profile.backend,))
        version = _version(cmd, 5.0)
        ok = shutil.which(cmd[0]) is not None
        return {"ok": ok, "kind": "cli", "message": f"{profile.backend} 명령을 찾았습니다({version or '버전 확인 불가'})." if ok
                else f"{profile.backend} 명령을 찾을 수 없습니다.", "models": None, "usage": None}
    key = environ.get(profile.api_key_env or "")
    if not key:
        return {"ok": False, "kind": "http", "message": f"키 환경 변수 {profile.api_key_env} 가 설정되어 있지 않습니다.", "models": None, "usage": None}
    base = openai_base(profile.base_url)
    try:
        code, data = _get(base + "/models", key, timeout)
    except (urllib.error.URLError, OSError, ValueError) as err:
        reason = getattr(err, "reason", err)
        return {"ok": False, "kind": "http", "message": f"연결할 수 없습니다: {reason}", "models": None, "usage": None}
    if code != 200 or not isinstance(data, dict):
        hint = " 키를 확인하세요." if code in (401, 403) else ""
        return {"ok": False, "kind": "http", "message": f"모델 목록 요청이 {code} 로 끝났습니다.{hint}", "models": None, "usage": None}
    items = [m for m in data.get("data", []) if isinstance(m, dict)]
    avail = [m for m in items if m.get("available", True) is True]
    models = {"total": len(items), "available": len(avail), "sample": [str(m.get("id")) for m in avail[:8]]}
    usage = None
    try:
        ucode, udata = _get(base + "/usage", key, timeout)
        usage = _usage(udata) if ucode == 200 else None
    except (urllib.error.URLError, OSError, ValueError):
        usage = None
    return {"ok": True, "kind": "http", "message": f"연결됐습니다. 모델 {models['total']}개 중 {models['available']}개 사용 가능.", "models": models, "usage": usage}
