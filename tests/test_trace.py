"""claude 사용량·활동 기록 정규화(D49, D50). 모양은 실제 `claude -p --output-format stream-json --verbose` 출력(2.1.302)에서 따왔다."""

from sglab.trace import MAX_EVENTS, condense_trace, cost_basis, normalize_models, normalize_usage

USAGE = {
    "input_tokens": 9599, "output_tokens": 792, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 50,
    "output_tokens_details": {"thinking_tokens": 30}, "server_tool_use": {"web_search_requests": 1, "web_fetch_requests": 2},
}
MODEL_USAGE = {
    "claude-sonnet-4-5": {"inputTokens": 9599, "outputTokens": 792, "cacheReadInputTokens": 100, "cacheCreationInputTokens": 50,
                          "thinkingTokens": 30, "costUSD": 0.04, "costBasis": "list", "provider": "firstParty", "contextWindow": 200000},
}


def test_usage_is_split_by_token_kind():
    u = normalize_usage(USAGE)
    assert u == {"inputTokens": 9599, "outputTokens": 792, "cacheReadTokens": 100, "cacheCreationTokens": 50,
                 "thinkingTokens": 30, "webSearchRequests": 1, "webFetchRequests": 2}


def test_usage_missing_or_malformed_is_zero():
    assert normalize_usage(None)["inputTokens"] == 0
    assert normalize_usage({"input_tokens": "x", "output_tokens_details": 3})["thinkingTokens"] == 0


def test_models_keep_per_model_cost_and_basis():
    models = normalize_models(MODEL_USAGE)
    assert models == [{"model": "claude-sonnet-4-5", "inputTokens": 9599, "outputTokens": 792, "cacheReadTokens": 100,
                       "cacheCreationTokens": 50, "thinkingTokens": 30, "costUsd": 0.04, "costBasis": "list",
                       "provider": "firstParty", "contextWindow": 200000}]
    assert cost_basis(models) == "list"


def test_cost_basis_unknown_and_mixed():
    assert cost_basis([]) == "unknown"
    assert cost_basis([{"costBasis": "list"}, {"costBasis": "actual"}]) == "mixed"
    assert normalize_models({"m": {}})[0]["costBasis"] == "unknown"


def test_trace_extracts_thinking_tool_result_and_text_in_order():
    events = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "파일을 읽어야 한다"}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "a.txt"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "1\thello"}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "끝"}]}},
        {"type": "result", "subtype": "success"},
    ]
    t = condense_trace(events)
    assert [x["kind"] for x in t] == ["thinking", "tool", "result", "text"]
    assert t[1]["name"] == "Read" and "a.txt" in t[1]["input"]
    assert t[2]["id"] == "t1" and t[2]["text"] == "1\thello" and t[2]["error"] is False


def test_trace_truncates_long_results_and_flags_errors():
    ev = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "x", "is_error": True,
                                                   "content": [{"type": "text", "text": "e" * 5000}]}]}}
    item = condense_trace([ev])[0]
    assert item["error"] is True and len(item["text"]) < 1600 and "생략" in item["text"]


def test_trace_caps_event_count():
    ev = {"type": "assistant", "message": {"content": [{"type": "text", "text": "x"}]}}
    t = condense_trace([ev] * (MAX_EVENTS + 5))
    assert len(t) == MAX_EVENTS + 1 and t[-1]["kind"] == "note" and "5개" in t[-1]["text"]


def test_trace_ignores_unknown_shapes():
    assert condense_trace([{"type": "assistant"}, {"type": "assistant", "message": {"content": "str"}}, {"type": "user", "message": {"content": [3]}}]) == []
