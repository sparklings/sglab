"""호출 기록 화면: 사용량·모델별 금액·에이전트 활동(D49, D50). 모두 HTML 이스케이프되어야 한다.

대상: ui.call_page, ui.run_page 의 토큰·호출 목록, server 의 `/runs/<id>/calls/<파일>` 와 `/api` 상세의 `calls`.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest
from test_runs import write_run

from sglab import ui
from sglab.server import make_server, route

RUN = "20261226-090000"
CALL = {
    "stage": "implement", "prompt": "<script>alert(1)</script> 프롬프트", "systemPrompt": "시스템", "tools": ["Read"],
    "structured": {"summary": "완료"}, "text": "t", "costUsd": 0.04, "durationMs": 61000, "turns": 3, "denials": ["Bash curl x"],
    "usage": {"inputTokens": 9599, "outputTokens": 792, "cacheReadTokens": 100, "cacheCreationTokens": 50, "thinkingTokens": 30},
    "models": [{"model": "claude-sonnet-4-5", "provider": "firstParty", "inputTokens": 9599, "outputTokens": 792, "cacheReadTokens": 100,
                "cacheCreationTokens": 50, "thinkingTokens": 30, "costUsd": 0.04, "costBasis": "list"}],
    "costBasis": "list", "stopReason": "end_turn",
    "trace": [
        {"kind": "thinking", "text": "생각 <b>굵게</b>"},
        {"kind": "tool", "id": "t1", "name": "Read", "input": '{"file_path": "a.txt"}'},
        {"kind": "result", "id": "t1", "error": True, "text": "없는 파일 <img src=x>"},
    ],
}


@pytest.fixture
def logs(tmp_path):
    write_run(tmp_path, RUN, steps=[("implement", None)], total=0.04, logs=[("implement", "work", 0.04)],
              extra_run={"usage": CALL["usage"], "costBasis": "list"})
    (tmp_path / RUN / "01-implement-work.json").write_text(json.dumps(CALL, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def test_api_detail_lists_calls_and_run_usage(logs):
    code, body = route(logs, f"/api/runs/{RUN}")
    assert code == 200 and body["usage"]["inputTokens"] == 9599 and body["costBasis"] == "list"
    (call,) = body["calls"]
    assert call["file"] == "01-implement-work.json" and call["toolCalls"] == 1 and call["inputTokens"] == 9599 and call["outputTokens"] == 792


def test_call_page_shows_usage_models_basis_and_trace_escaped():
    html = ui.call_page(RUN, "01-implement-work.json", CALL, control=False)
    assert "정가 환산 추정" in html and "claude-sonnet-4-5" in html and "9,599" in html
    assert "<script>" not in html and "&lt;script&gt;" in html  # 프롬프트
    assert "<b>굵게</b>" not in html and "<img" not in html  # 사고·도구 결과
    assert "Read" in html and "없는 파일" in html and "거부된 도구 호출" in html and "Bash curl x" in html


def test_call_page_without_trace_or_usage_is_graceful():
    html = ui.call_page(RUN, "01-x-work.json", {"stage": "x", "error": "실패", "status": "agent-error"}, control=False)
    assert "활동 기록이 없습니다" in html and "실패" in html


def test_run_page_has_token_table_and_call_links(logs):
    code, detail = route(logs, f"/api/runs/{RUN}")
    html = ui.run_page(detail, control=False, token="")
    assert "토큰 사용량" in html and "9,599" in html and f"/runs/{RUN}/calls/01-implement-work.json" in html
    assert "정가 환산 추정" in html


def test_http_call_page_and_bad_names(logs):
    server = make_server(logs, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(f"{base}/runs/{RUN}/calls/01-implement-work.json") as r:
            assert r.status == 200 and "에이전트 활동" in r.read().decode("utf-8")
        for bad in (f"/runs/{RUN}/calls/99-none-work.json", f"/runs/{RUN}/calls/..%2Frun.json", f"/runs/{RUN}/calls/02-spec-gate.json", "/runs/nope/calls/01-a-work.json"):
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(base + bad)
            assert err.value.code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_call_page_shows_backend_profile_and_unbilled_list_estimate():
    data = {**CALL, "costUsd": 0.0, "costBasis": "free", "listCostUsd": 0.04, "backend": "claude", "profile": "freellm"}
    html = ui.call_page(RUN, "01-implement-work.json", data, control=False)
    assert "무료" in html and "청구되지 않음" in html and "$0.0400" in html and "프로필 freellm" in html and "백엔드 claude" in html
