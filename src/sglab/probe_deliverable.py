"""workspace 결과물(Flask 앱)을 서버 없이 시험한다. 에이전트가 못 하는 "실행 확인"의 사람/CI 쪽 대용.

사용(결과물의 가상환경으로 돌려야 flask 를 쓸 수 있다):
    uv run --project workspace python src/sglab/probe_deliverable.py workspace

Flask 테스트 클라이언트만 쓰므로 포트를 열지 않고, 임시 DB 파일을 새로 만들어 쓴다(결과물의 DB 파일은 건드리지 않는다).
결과물이 `app.py` 에 `create_app(db 경로)` 또는 `create_app({"DATABASE": ...})` 를 가진다고 가정한다(운영 팩토리의 스펙).
시험 대상(경로·메서드·폼 필드)은 앱의 `url_map` 과 인자 없는 GET 페이지의 폼에서 찾는다. 특정 앱을 가정하지 않는다.
500 응답이나 예외가 하나라도 있으면 종료 코드 1. 결과는 한 줄 JSON 으로 출력한다. docs/decisions.md D34, D35.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

BIG_ID = "99999999999999999999"


def load_app(ws: str):
    sys.path.insert(0, ws)
    os.chdir(ws)
    spec = importlib.util.spec_from_file_location("appmod", os.path.join(ws, "app.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    db = os.path.join(tempfile.mkdtemp(), "probe.db")
    try:
        app = mod.create_app(db)
    except TypeError:
        app = mod.create_app({"DATABASE": db, "TESTING": True})
    app.config["TESTING"] = False  # 500 을 예외가 아니라 응답으로 받는다
    app.logger.disabled = True  # 500 의 트레이스백이 출력을 덮지 않게 한다
    return app


def code(fn):
    try:
        return fn().status_code
    except Exception as err:  # noqa: BLE001 - 시험 도구: 어떤 예외든 결과로 기록
        return f"예외:{type(err).__name__}"


PARAM = re.compile(r"<(?:(?P<conv>[^:>]+):)?(?P<name>[^>]+)>")
BAD_VALUES = {"큰 값": BIG_ID, "음수": "-1", "0": "0", "문자": "abc"}


def url_variants(rule: str) -> dict[str, str]:
    """경로 인자가 있는 규칙을 경계 값으로 채운 URL 들. 인자가 없으면 빈 dict."""
    if not PARAM.search(rule):
        return {}
    return {label: PARAM.sub(lambda m: val, rule) for label, val in BAD_VALUES.items()}


def form_fields(html: str) -> list[str]:
    """HTML 폼의 입력 이름들(input·textarea·select). 순서를 지키고 중복을 뺀다."""
    names = re.findall(r"<(?:input|textarea|select)\b[^>]*?\bname=[\"']([^\"']+)[\"']", html, flags=re.I)
    return list(dict.fromkeys(names))


def _rules(app) -> list:
    return [r for r in app.url_map.iter_rules() if r.endpoint != "static"]


def _payloads(fields: list[str]) -> dict[str, dict]:
    """폼 필드 이름만 아는 상태에서 만드는 경계 입력들(어떤 앱이든 같은 방식)."""
    f = fields or ["name"]
    def fill(v):
        return {k: v for k in f}
    first = f[0]
    return {
        "10만자 값": fill("가" * 100000),
        "NUL 문자": fill("a\x00b"),
        "필드 없음": {},
        "첫 필드만": {first: "x"},
        "SQL 메타문자": fill("x'); DROP TABLE t;--%_\\"),
        "HTML": fill("<script>alert(1)</script>"),
    }


def probe(app) -> dict:
    """앱의 `url_map` 에서 시험 대상을 찾아 경계 입력을 넣어 본다. 특정 앱(경로·필드)을 가정하지 않는다."""
    c = app.test_client()
    r: dict = {}
    rules = _rules(app)
    gets = sorted({x.rule for x in rules if "GET" in x.methods and not x.arguments})
    # 폼 필드 이름은 인자 없는 GET 페이지에서 찾는다
    fields: list[str] = []
    pages: dict[str, str] = {}
    for path in gets:
        try:
            resp = c.get(path)
        except Exception as err:  # noqa: BLE001
            r[f"GET {path}"] = f"예외:{type(err).__name__}"
            continue
        r[f"GET {path}"] = resp.status_code
        if resp.status_code == 200:
            pages[path] = resp.get_data(as_text=True)
            fields += [n for n in form_fields(pages[path]) if n not in fields]
    r["GET 경로 수"] = len(gets)
    r["폼 필드"] = fields
    payloads = _payloads(fields)
    # 경로 인자 경계 값: 모든 메서드에 시도한다(5xx 만 문제다)
    for x in rules:
        for label, url in url_variants(x.rule).items():
            for method in sorted(x.methods & {"GET", "POST"}):
                kw = {"data": {n: "a" for n in (fields or ["name"])}} if method == "POST" else {}
                r[f"{method} {x.rule} {label}"] = code(lambda url=url, method=method, kw=kw: getattr(c, method.lower())(url, **kw))
    # 인자 없는 POST: 경계 입력
    posts = sorted({x.rule for x in rules if "POST" in x.methods and not x.arguments})
    for path in posts:
        for label, data in payloads.items():
            r[f"POST {path} {label}"] = code(lambda path=path, data=data: c.post(path, data=data))
    # HTML 이스케이프: 넣은 <script> 가 어느 페이지에서든 그대로 나오면 안 된다
    raw = "<script>alert(1)</script>"
    r["HTML 이스케이프"] = all(raw not in c.get(path).get_data(as_text=True) for path in pages)
    # 공격 뒤에도 페이지가 열려야 한다
    for path in pages:
        r[f"GET {path} 아직 정상"] = code(lambda path=path: c.get(path)) == 200
    # 중복 제출과 동시 요청: 데이터베이스 잠김 같은 500 이 나지 않아야 한다
    if posts:
        path, body = posts[0], {n: "같은 값" for n in (fields or ["name"])}
        r["중복 제출"] = [code(lambda: c.post(path, data=body)) for _ in range(2)]
        def create(i):
            return code(lambda: app.test_client().post(path, data={n: f"동시 {i}" for n in (fields or ["name"])}))
        with ThreadPoolExecutor(max_workers=16) as pool:
            r["동시 요청 16건"] = sorted(set(map(str, pool.map(create, range(48)))))
    # 검색(있을 때만): 흔한 이름의 질의 인자를 시도해 500 이 나지 않는지 본다
    if "/" in pages:
        base = c.get("/").get_data(as_text=True)
        found = [q for q in ("q", "query", "search", "keyword") if c.get("/", query_string={q: "동시 1"}).get_data(as_text=True) != base]
        r["검색 인자"] = found[0] if found else None
        if found:
            q = found[0]
            for name, val in {"검색 %": "%", "검색 _": "_", "검색 따옴표": "'\"", "검색 10만자": "가" * 100000, "검색 빈값": ""}.items():
                r[name] = code(lambda val=val: c.get("/", query_string={q: val}))
    return r


INFO_KEYS = {"GET 경로 수", "폼 필드", "검색 인자"}  # 상태 코드가 아닌 참고 정보


def failures(result: dict) -> list[str]:
    bad = []
    for key, val in result.items():
        if key in INFO_KEYS:
            continue
        vals = val if isinstance(val, list) else [val]
        if any(isinstance(v, str) and (v.startswith("예외") or v.startswith("5")) or v == 500 or (isinstance(v, int) and v >= 500) for v in vals):
            bad.append(key)
    return bad


def main() -> int:
    if len(sys.argv) != 2:
        print("사용법: probe_deliverable.py <결과물 폴더>", file=sys.stderr)
        return 2
    result = probe(load_app(os.path.abspath(sys.argv[1])))
    bad = failures(result)
    print(json.dumps({**result, "실패": bad}, ensure_ascii=False))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
