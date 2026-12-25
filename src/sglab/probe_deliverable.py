"""workspace 결과물(Flask 앱)을 서버 없이 시험한다. 에이전트가 못 하는 "실행 확인"의 사람/CI 쪽 대용.

사용(결과물의 가상환경으로 돌려야 flask 를 쓸 수 있다):
    uv run --project workspace python src/sglab/probe_deliverable.py workspace

Flask 테스트 클라이언트만 쓰므로 포트를 열지 않고, 임시 DB 파일을 새로 만들어 쓴다(결과물의 memo.db 는 건드리지 않는다).
결과물이 `app.py` 에 `create_app(db 경로)` 또는 `create_app({"DATABASE": ...})` 를 가진다고 가정한다(운영 팩토리의 스펙).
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


def probe(app) -> dict:
    c = app.test_client()
    r: dict = {}
    for name, fn in {
        "큰 id GET edit": lambda: c.get(f"/{BIG_ID}/edit"),
        "큰 id POST edit": lambda: c.post(f"/{BIG_ID}/edit", data={"title": "a", "body": ""}),
        "큰 id POST delete": lambda: c.post(f"/{BIG_ID}/delete"),
        "음수 id GET edit": lambda: c.get("/-1/edit"),
        "0 id POST delete": lambda: c.post("/0/delete"),
        "문자 id GET edit": lambda: c.get("/abc/edit"),
        "10만자 제목": lambda: c.post("/create", data={"title": "가" * 100000, "body": ""}),
        "10만자 본문": lambda: c.post("/create", data={"title": "x", "body": "나" * 100000}),
        "NUL 문자": lambda: c.post("/create", data={"title": "a\x00b", "body": "c\x00d"}),
        "제목 필드 없음": lambda: c.post("/create", data={"body": "본문만"}),
        "SQL 메타문자": lambda: c.post("/create", data={"title": "x'); DROP TABLE memos;--", "body": "%_\\"}),
    }.items():
        r[name] = code(fn)
    c.post("/create", data={"title": "<script>alert(1)</script>", "body": "<b>x</b>"})
    page = c.get("/").get_data(as_text=True)
    r["HTML 이스케이프"] = "&lt;script&gt;" in page and "<script>alert(1)</script>" not in page
    r["목록 아직 정상"] = code(lambda: c.get("/")) == 200  # DROP TABLE 시도 뒤에도 목록이 열려야 한다
    # 같은 내용을 두 번 제출: 서버가 죽지 않고 둘 다 정상 응답이면 된다(중복 막기는 스펙에 없으면 요구하지 않는다)
    r["중복 제출"] = [code(lambda: c.post("/create", data={"title": "같은 제목", "body": ""})) for _ in range(2)]
    # 동시 생성: 데이터베이스 잠김 같은 500 이 나지 않아야 한다
    def create(i):
        return code(lambda: app.test_client().post("/create", data={"title": f"동시 {i}", "body": "x"}))
    with ThreadPoolExecutor(max_workers=16) as pool:
        r["동시 생성 16건"] = sorted(set(map(str, pool.map(create, range(48)))))
    # 검색(있을 때만): 흔한 이름의 질의 인자를 시도해 500 이 나지 않는지 본다
    base = c.get("/").get_data(as_text=True)  # 인자를 무시하는 앱과 구분하려고 결과가 달라지는 인자만 검색으로 본다
    found = [q for q in ("q", "query", "search", "keyword") if c.get("/", query_string={q: "동시 1"}).get_data(as_text=True) != base]
    r["검색 인자"] = found[0] if found else None
    if found:
        q = found[0]
        for name, val in {"검색 %": "%", "검색 _": "_", "검색 따옴표": "'\"", "검색 10만자": "가" * 100000, "검색 빈값": ""}.items():
            r[name] = code(lambda val=val: c.get("/", query_string={q: val}))
        hit = c.get("/", query_string={q: "동시 1"}).get_data(as_text=True)
        r["검색 결과 반영"] = "동시 1" in hit and "같은 제목" not in hit
        pct = c.get("/", query_string={q: "%"}).get_data(as_text=True)
        r["검색 %가 전체 일치 아님"] = "같은 제목" not in pct  # LIKE 와일드카드를 그대로 쓰면 전부 나온다(참고용)
    r["총 N개 표시"] = bool(re.search(r"총\s*\d+\s*개", c.get("/").get_data(as_text=True)))
    return r


def failures(result: dict) -> list[str]:
    bad = []
    for key, val in result.items():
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
