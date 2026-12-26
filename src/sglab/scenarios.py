"""확인 시나리오(P8, D71): 스펙이 정한 요구를 sglab 이 직접 실행 중인 결과물에 시험한다(에이전트 호출 없음).

시나리오는 `SPEC.md` 의 ```sglab-checks 코드 블록(JSON)에 담는다. 사람이 스펙 게이트에서 읽고 고칠 수 있다.
오래된 스펙의 시나리오가 새 실행에 섞이지 않게, `SPEC.md` 가 이번 실행 시작 뒤에 쓰였을 때만 쓴다(`load(since=...)`).

형식(웹 앱·API 는 `steps`, CLI 는 `cli` + `expect`):

    {"scenarios": [
      {"name": "본문으로도 검색된다",
       "steps": [
         {"do": "POST /create", "form": {"title": "사과", "body": "과일"}, "save": {"id": "/posts/(\\\\d+)"}, "expect": {"status": 303}},
         {"do": "GET /?q=과일", "expect": {"status": 200, "contains": ["사과"]}}]},
      {"name": "세 번 반복", "cli": {"args": "--n 3", "stdin": "hi"}, "expect": {"exit": 0, "contains": ["hihihi"]}}]}

`save` 는 `Location` 헤더, 없으면 본문에서 정규식 첫 묶음을 뽑아 뒤 단계의 `{이름}` 자리에 넣는다. 요청은 서버 주소(127.0.0.1)로만 가고 리다이렉트는 따라가지 않는다.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from .verify import Check

MAX_SCENARIOS, MAX_STEPS = 30, 20
MAX_BODY, REQUEST_TIMEOUT, CLI_TIMEOUT = 200_000, 10.0, 30
ERROR_PREFIX = "형식 오류"
_BLOCK = re.compile(r"```sglab-checks[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.S)
_DO = re.compile(r"(GET|POST|PUT|PATCH|DELETE) (/(?!/)\S*)")
_VAR = re.compile(r"\{([A-Za-z_]\w*)\}")
_EXPECT_LISTS = ("contains", "not_contains")


def _bad_expect(exp: object, *, cli: bool) -> str | None:
    if not isinstance(exp, dict):
        return "expect 는 객체여야 한다"
    st = exp.get("status")
    if st is not None and not (isinstance(st, int) and not isinstance(st, bool) or isinstance(st, list) and st and all(isinstance(x, int) for x in st)):
        return "status 는 정수 또는 정수 목록이어야 한다"
    for k in _EXPECT_LISTS:
        v = exp.get(k)
        if v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            return f"{k} 는 문자열 목록이어야 한다"
    if "exit" in exp and not isinstance(exp["exit"], int):
        return "exit 는 정수여야 한다"
    if not cli and not any(k in exp for k in ("status", "contains", "not_contains", "json")):
        return "expect 에 status·contains·not_contains·json 중 하나는 있어야 한다"
    return None


def parse_scenarios(text: str) -> tuple[list[dict] | None, str | None]:
    """스펙 글에서 시나리오를 뽑는다. 블록이 없으면 (None, None), 형식이 틀리면 (None, 사유)."""
    m = _BLOCK.search(text)
    if not m:
        return None, None
    try:
        data = json.loads(m.group(1))
    except ValueError as err:
        return None, f"sglab-checks 블록이 올바른 JSON 이 아니다: {err}"
    items = data.get("scenarios") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None, "sglab-checks 에는 scenarios 목록이 있어야 한다"
    if len(items) > MAX_SCENARIOS:
        return None, f"시나리오는 {MAX_SCENARIOS}개까지다({len(items)}개)"
    for i, s in enumerate(items, 1):
        where = f"시나리오 {i}"
        if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not s["name"].strip():
            return None, f"{where}: name 이 필요하다"
        if "cli" in s:
            cli = s["cli"]
            if not isinstance(cli, dict) or not isinstance(cli.get("args", ""), str) or not isinstance(cli.get("stdin", ""), str):
                return None, f"{where}: cli 는 args·stdin 문자열을 가진 객체여야 한다"
            err = _bad_expect(s.get("expect"), cli=True)
            if err:
                return None, f"{where}: {err}"
            continue
        steps = s.get("steps")
        if not isinstance(steps, list) or not steps:
            return None, f"{where}: steps 가 비어 있다"
        if len(steps) > MAX_STEPS:
            return None, f"{where}: 단계는 {MAX_STEPS}개까지다"
        for j, st in enumerate(steps, 1):
            if not isinstance(st, dict) or not isinstance(st.get("do"), str) or not _DO.fullmatch(st["do"]):
                return None, f"{where} 단계 {j}: do 는 '메서드 /경로'(GET·POST·PUT·PATCH·DELETE, 같은 서버의 경로만) 여야 한다"
            err = _bad_expect(st.get("expect"), cli=False)
            if err:
                return None, f"{where} 단계 {j}: {err}"
            if "form" in st and not isinstance(st["form"], dict):
                return None, f"{where} 단계 {j}: form 은 객체여야 한다"
            if "save" in st and not (isinstance(st["save"], dict) and all(isinstance(v, str) for v in st["save"].values())):
                return None, f"{where} 단계 {j}: save 는 {{이름: 정규식}} 이어야 한다"
    return items, None


def load(workdir: Path, since: float | None = None) -> tuple[list[dict] | None, str]:
    """작업 폴더 SPEC.md 의 시나리오. (시나리오 또는 None, 메모). 메모가 `형식 오류` 로 시작하면 틀린 블록이다.
    `since`(실행 시작 시각)보다 먼저 쓴 스펙이면 이전 실행의 것이라 쓰지 않는다."""
    path = Path(workdir) / "SPEC.md"
    try:
        stat = path.stat()
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, ""
    if since is not None and stat.st_mtime < since - 2:
        return None, "SPEC.md 가 이전 실행의 것이라 확인 시나리오를 쓰지 않았다"
    scenarios, err = parse_scenarios(text)
    if err:
        return None, f"{ERROR_PREFIX}: {err}"
    return scenarios, ""


# ---- HTTP ----
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _subst(value, vars_: dict[str, str]):
    """문자열 안의 {이름} 을 바꾼다. 정해지지 않은 이름은 KeyError(이름)."""
    if isinstance(value, str):
        return _VAR.sub(lambda m: vars_[m.group(1)] if m.group(1) in vars_ else (_ for _ in ()).throw(KeyError(m.group(1))), value)
    if isinstance(value, dict):
        return {k: _subst(v, vars_) for k, v in value.items()}
    if isinstance(value, list):
        return [_subst(v, vars_) for v in value]
    return value


def _subset(exp, act, path="") -> str | None:
    """exp 가 act 의 부분집합인가. 아니면 어디가 다른지."""
    if isinstance(exp, dict):
        if not isinstance(act, dict):
            return f"{path or '(최상위)'}: 객체가 아니다"
        for k, v in exp.items():
            if k not in act:
                return f"{path}.{k}: 없다".lstrip(".")
            bad = _subset(v, act[k], f"{path}.{k}".lstrip("."))
            if bad:
                return bad
        return None
    if isinstance(exp, list):
        if not isinstance(act, list) or len(exp) != len(act):
            return f"{path or '(최상위)'}: 목록 길이가 다르다(기대 {len(exp)}, 실제 {len(act) if isinstance(act, list) else '목록 아님'})"
        for i, (e, a) in enumerate(zip(exp, act)):
            bad = _subset(e, a, f"{path}[{i}]")
            if bad:
                return bad
        return None
    return None if exp == act else f"{path or '(값)'}: 기대 {exp!r}, 실제 {act!r}"


def _check_body(do: str, status: int, body: str, exp: dict) -> str:
    want = exp.get("status")
    if want is not None:
        allowed = want if isinstance(want, list) else [want]
        if status not in allowed:
            return f"{do} → {status} (기대 {'·'.join(map(str, allowed))})"
    for s in exp.get("contains") or []:
        if s not in body:
            return f"{do} → 응답에 '{s}' 가 없다(상태 {status})"
    for s in exp.get("not_contains") or []:
        if s in body:
            return f"{do} → 응답에 들어 있으면 안 되는 '{s}' 가 있다(상태 {status})"
    if "json" in exp:
        try:
            data = json.loads(body)
        except ValueError:
            return f"{do} → 응답이 JSON 이 아니다(상태 {status})"
        bad = _subset(exp["json"], data)
        if bad:
            return f"{do} → 응답 JSON 이 기대와 다르다: {bad}"
    return ""


def _request(base: str, method: str, path: str, form: dict | None, js, timeout: float) -> tuple[int, dict, str]:
    data, headers = None, {}
    if js is not None:
        data, headers = json.dumps(js, ensure_ascii=False).encode("utf-8"), {"Content-Type": "application/json"}
    elif form is not None:
        from urllib.parse import urlencode
        data, headers = urlencode({k: str(v) for k, v in form.items()}).encode("utf-8"), {"Content-Type": "application/x-www-form-urlencoded"}
    elif method in ("POST", "PUT", "PATCH"):
        data, headers = b"", {"Content-Type": "application/x-www-form-urlencoded"}
    from urllib.parse import quote
    req = urllib.request.Request(base + quote(path, safe="/?&=%:+@,;~*'()!$-._"), data=data, method=method, headers=headers)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        r = opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as err:
        r = err
    with r:
        body = r.read(MAX_BODY).decode("utf-8", errors="replace")
        return r.status if hasattr(r, "status") else r.code, dict(r.headers), body


def run_http(base: str, scenarios: list[dict], *, timeout: float = REQUEST_TIMEOUT) -> list[dict]:
    """웹 앱·API 시나리오(`steps` 가 있는 것)를 순서대로 실행한다. 서버 상태(임시 DB)는 시나리오끼리 이어진다."""
    results = []
    for s in scenarios:
        if "steps" not in s:
            continue
        vars_: dict[str, str] = {}
        failure, failed_step = "", 0
        for n, st in enumerate(s["steps"], 1):
            method, path = _DO.fullmatch(st["do"]).groups()
            try:
                path = _subst(path, vars_)
                form = _subst(st.get("form"), vars_) if "form" in st else None
                js = _subst(st.get("json"), vars_) if "json" in st else None
            except KeyError as err:
                failure, failed_step = f"{method} {path} → 변수 {{{err.args[0]}}} 가 정해지지 않았다(앞 단계의 save 가 맞지 않았다)", n
                break
            do = f"{method} {path}"
            try:
                status, headers, body = _request(base, method, path, form, js, timeout)
            except (urllib.error.URLError, OSError, ValueError) as err:
                failure, failed_step = f"{do} → 연결 실패({type(err).__name__})", n
                break
            failure = _check_body(do, status, body, st["expect"])
            if not failure:
                for name, pattern in (st.get("save") or {}).items():
                    m = None
                    try:
                        m = re.search(pattern, headers.get("Location", "") or "") or re.search(pattern, body)
                    except re.error:
                        pass
                    if not m or not m.groups():
                        failure = f"{do} → save '{name}' 정규식이 맞는 곳이 없다({pattern})"
                        break
                    vars_[name] = m.group(1)
            if failure:
                failed_step = n
                break
        results.append({"name": s["name"], "ok": not failure, "failure": failure[:300], "failedStep": failed_step})
    return results


# ---- CLI ----
def default_cli_runner(cmd: list[str], cwd: Path, stdin: str, timeout: float) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    try:
        p = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 124, f"{timeout:g}초 안에 끝나지 않았다"
    except OSError as err:
        return 127, str(err)
    return p.returncode, (p.stdout + p.stderr)[:MAX_BODY]


def run_cli(script: Path, workdir: Path, scenarios: list[dict], *, runner: Callable[[list[str], Path, str, float], tuple[int, str]] = default_cli_runner) -> list[dict]:
    """CLI 시나리오(`cli` 가 있는 것): 인자·표준입력을 넣어 한 번 실행하고 종료 코드와 출력을 본다."""
    results = []
    for s in scenarios:
        if "cli" not in s:
            continue
        try:
            argv = shlex.split(s["cli"].get("args", ""), posix=True)
        except ValueError as err:
            results.append({"name": s["name"], "ok": False, "failure": f"인자를 해석하지 못했다: {err}", "failedStep": 1})
            continue
        rc, out = runner(["uv", "run", "python", Path(script).name, *argv], Path(workdir), s["cli"].get("stdin", ""), CLI_TIMEOUT)
        exp, failure = s["expect"], ""
        want = exp.get("exit", 0)
        if rc != want:
            failure = f"종료 코드 {rc} (기대 {want}): {out.strip()[-120:]}"
        else:
            failure = _check_body(f"실행({s['cli'].get('args', '')})", 200, out, {k: v for k, v in exp.items() if k in ("contains", "not_contains", "json")})
        results.append({"name": s["name"], "ok": not failure, "failure": failure[:300], "failedStep": 0 if not failure else 1})
    return results


def to_check(results: list[dict]) -> Check | None:
    if not results:
        return None
    failed = [r for r in results if not r["ok"]]
    if not failed:
        return Check("확인 시나리오", True, f"{len(results)}개 시나리오 통과")
    shown = "; ".join(f"{r['name']}: {r['failure']}" for r in failed[:3]) + (f" 외 {len(failed) - 3}개" if len(failed) > 3 else "")
    return Check("확인 시나리오", False, f"{len(results) - len(failed)}/{len(results)} 통과 — 실패: {shown}")
