"""agent.py 테스트: 명령 구성과 서브프로세스 호출(가짜 claude). docs/decisions.md D26~D29."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from sglab.agent import (
    DEFAULT_BASH_ALLOW,
    READ_TOOLS,
    AgentConfig,
    AgentError,
    bash_allow_for,
    build_command,
    call_agent,
    permission_mode_for,
    tools_for_role,
)

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_claude.py"
SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}


def config(tmp_path, **kw) -> AgentConfig:
    return AgentConfig(workdir=tmp_path / "ws", command=(sys.executable, str(FAKE)), **kw)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """가짜 에이전트 응답 스크립트를 쓰고 호출 기록 파일 경로를 돌려준다."""
    log = tmp_path / "calls.jsonl"

    def install(script: dict) -> Path:
        path = tmp_path / "script.json"
        path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
        monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(path))
        monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
        return log

    return install


def calls(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


PROMPT = "# 현재 단계: triage (담당: triager)\n요청을 읽는다."


class TestRoleTools:
    def test_implement_can_edit_and_run_bash(self):
        assert set(tools_for_role("implement")) == {*READ_TOOLS, "Edit", "Write", "Bash"}

    def test_spec_can_write_but_not_run_commands(self):
        tools = tools_for_role("spec")
        assert "Write" in tools and "Bash" not in tools

    @pytest.mark.parametrize("role", ["triage", "foreman", "unknown", None])
    def test_everyone_else_is_read_only(self, role):
        assert tools_for_role(role) == READ_TOOLS

    def test_reviewer_can_run_commands_but_cannot_edit(self):
        # 리뷰어는 테스트를 직접 돌려 구현자의 보고를 검증한다. 파일 편집 도구는 여전히 없다(D29).
        tools = tools_for_role("review")
        assert tools == (*READ_TOOLS, "Bash") and not {"Edit", "Write"} & set(tools)


class TestBashPolicy:
    def test_editing_roles_get_the_full_allowlist(self, tmp_path):
        assert bash_allow_for(config(tmp_path), tools_for_role("implement")) == DEFAULT_BASH_ALLOW

    def test_non_editing_roles_may_only_run_tests(self, tmp_path):
        allow = bash_allow_for(config(tmp_path), tools_for_role("review"))
        assert allow == ("Bash(uv run pytest*)",)  # uv sync 는 환경을 바꾸므로 리뷰어에게 주지 않는다

    def test_no_bash_no_allowlist(self, tmp_path):
        assert bash_allow_for(config(tmp_path), READ_TOOLS) == ()

    def test_non_editing_bash_runs_in_dont_ask_mode(self, tmp_path):
        # acceptEdits 는 작업 폴더 안의 파일 명령(mkdir 등)을 허용 목록과 무관하게 승인한다. dontAsk 는 목록 밖을 모두 거부한다.
        assert permission_mode_for(config(tmp_path), tools_for_role("review")) == "dontAsk"

    def test_other_roles_keep_the_configured_mode(self, tmp_path):
        cfg = config(tmp_path)
        assert permission_mode_for(cfg, tools_for_role("implement")) is None
        assert permission_mode_for(cfg, READ_TOOLS) is None

    def test_plan_mode_chosen_by_the_user_is_kept_for_reviewers(self, tmp_path):
        assert permission_mode_for(config(tmp_path, permission_mode="plan"), tools_for_role("review")) is None


class TestBuildCommand:
    def test_safety_flags_are_always_present(self, tmp_path):
        cmd = build_command(config(tmp_path), tools=READ_TOOLS, schema=SCHEMA)
        for flag in ("-p", "--no-session-persistence", "--restricted"):
            assert flag in cmd
        assert cmd[cmd.index("--permission-prompts") + 1] == "none"
        assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits"
        assert json.loads(cmd[cmd.index("--json-schema") + 1]) == SCHEMA

    def test_tools_are_listed_last(self, tmp_path):
        cmd = build_command(config(tmp_path), tools=("Read", "Grep"), schema=SCHEMA, system_prompt="규칙")
        assert cmd[cmd.index("--tools") :] == ["--tools", "Read", "Grep"]
        assert cmd[cmd.index("--append-system-prompt") + 1] == "규칙"

    def test_bash_allowlist_only_when_bash_is_a_tool(self, tmp_path):
        without = build_command(config(tmp_path), tools=READ_TOOLS, schema=SCHEMA)
        assert "--allowedTools" not in without
        with_bash = build_command(config(tmp_path), tools=tools_for_role("implement"), schema=SCHEMA)
        i = with_bash.index("--allowedTools")
        assert with_bash[i + 1 : i + 1 + len(DEFAULT_BASH_ALLOW)] == list(DEFAULT_BASH_ALLOW)
        assert "Bash(uv run pytest*)" in DEFAULT_BASH_ALLOW and not any("python" in p for p in DEFAULT_BASH_ALLOW)

    def test_never_bypasses_permissions(self, tmp_path):
        for mode in (None, "plan"):
            cmd = build_command(config(tmp_path), tools=READ_TOOLS, schema=SCHEMA, permission_mode=mode)
            assert "bypassPermissions" not in cmd and "--dangerously-skip-permissions" not in cmd

    def test_reviewer_command_allows_only_pytest_in_dont_ask_mode(self, tmp_path):
        cmd = build_command(config(tmp_path), tools=tools_for_role("review"), schema=SCHEMA)
        i = cmd.index("--allowedTools")
        assert cmd[i + 1] == "Bash(uv run pytest*)" and cmd[i + 2] == "--tools"  # 허용 목록은 pytest 하나뿐
        assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
        assert cmd[cmd.index("--tools") :] == ["--tools", "Read", "Grep", "Glob", "Bash"]

    def test_explicit_permission_mode_wins_over_the_role_default(self, tmp_path):
        cmd = build_command(config(tmp_path), tools=tools_for_role("review"), schema=SCHEMA, permission_mode="plan")
        assert cmd[cmd.index("--permission-mode") + 1] == "plan"

    def test_permission_mode_override_and_model(self, tmp_path):
        cmd = build_command(config(tmp_path, model="claude-haiku-5-5"), tools=READ_TOOLS, schema=SCHEMA, permission_mode="plan")
        assert cmd[cmd.index("--permission-mode") + 1] == "plan"
        assert cmd[cmd.index("--model") + 1] == "claude-haiku-5-5"

    def test_overlong_system_prompt_is_rejected(self, tmp_path):
        with pytest.raises(AgentError, match="너무 깁니다"):
            build_command(config(tmp_path), tools=READ_TOOLS, schema=SCHEMA, system_prompt="가" * 25_000)


class TestCallAgent:
    def test_parses_real_shaped_output(self, tmp_path, fake):
        log = fake({"work:triage": {"structured": {"summary": "범위 작음"}, "cost": 0.02, "denials": ["curl x"]}})
        result = call_agent(config(tmp_path), PROMPT, tools=READ_TOOLS, schema=SCHEMA)
        assert result.structured == {"summary": "범위 작음"}
        assert result.cost_usd == 0.02 and result.turns == 2 and result.duration_ms == 1200
        assert result.denials == ["Bash curl x"] and result.session_id == "fake-session"
        assert result.text == json.dumps({"summary": "범위 작음"}, ensure_ascii=False)
        assert len(calls(log)) == 1

    def test_runs_in_workdir_and_passes_prompt_on_stdin(self, tmp_path, fake):
        log = fake({"work:triage": {}})
        cfg = config(tmp_path)
        call_agent(cfg, PROMPT, tools=READ_TOOLS, schema=SCHEMA)
        (call,) = calls(log)
        assert Path(call["cwd"]).resolve() == cfg.workdir.resolve()  # 작업 폴더를 만들어 그 안에서 실행한다
        assert call["prompt"] == PROMPT  # 한글 프롬프트가 UTF-8 로 그대로 전달된다
        assert "--restricted" in call["argv"]

    def test_nonzero_exit_is_agent_error(self, tmp_path, fake):
        fake({"work:triage": {"exit": 3, "stderr": "boom"}})
        with pytest.raises(AgentError, match="종료 코드 3") as err:
            call_agent(config(tmp_path), PROMPT, tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.status == "agent-error" and "boom" in str(err.value)

    def test_non_json_output_is_agent_error(self, tmp_path, fake):
        fake({"work:triage": {"stdout": "안녕하세요"}})
        with pytest.raises(AgentError, match="JSON 이 아닙니다"):
            call_agent(config(tmp_path), PROMPT, tools=READ_TOOLS, schema=SCHEMA)

    def test_reported_error_is_agent_error(self, tmp_path, fake):
        fake({"work:triage": {"is_error": True}})
        with pytest.raises(AgentError, match="오류를 보고"):
            call_agent(config(tmp_path), PROMPT, tools=READ_TOOLS, schema=SCHEMA)

    def test_timeout_kills_the_process(self, tmp_path, fake):
        fake({"work:triage": {"sleep": 30}})
        cfg = config(tmp_path, timeout_s=1)
        with pytest.raises(AgentError) as err:
            call_agent(cfg, PROMPT, tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.status == "agent-timeout" and "1초" in str(err.value)

    def test_missing_command(self, tmp_path):
        cfg = AgentConfig(workdir=tmp_path / "ws", command=("no-such-agent-command-xyz",))
        with pytest.raises(AgentError) as err:
            call_agent(cfg, PROMPT, tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.status == "agent-not-found"

    def test_falls_back_to_json_in_result_text(self, tmp_path, fake):
        # structured_output 이 없는 출력(구버전)은 result 문자열의 JSON 을 쓴다.
        raw = {"is_error": False, "result": json.dumps({"summary": "문자열 JSON"}), "total_cost_usd": 0.0}
        fake({"work:triage": {"stdout": json.dumps(raw)}})
        result = call_agent(config(tmp_path), PROMPT, tools=READ_TOOLS, schema=SCHEMA)
        assert result.structured == {"summary": "문자열 JSON"}


class TestUsageAndTrace:
    """D49·D50: stream-json 이벤트와 result 의 사용량을 호출 결과에 담는다."""

    def test_command_streams_events(self, tmp_path):
        cmd = build_command(config(tmp_path), tools=READ_TOOLS, schema=SCHEMA)
        assert cmd[cmd.index("--output-format") + 1] == "stream-json" and "--verbose" in cmd  # stream-json 은 --verbose 가 필요하다

    def test_usage_models_and_basis_are_recorded(self, tmp_path, fake):
        fake({"work:triage": {"cost": 0.02}})
        r = call_agent(config(tmp_path), PROMPT, tools=READ_TOOLS, schema=SCHEMA)
        assert r.usage["inputTokens"] == 100 and r.usage["cacheReadTokens"] == 5 and r.usage["thinkingTokens"] == 3
        assert r.models[0]["model"] == "fake-model" and r.models[0]["costUsd"] == 0.02
        assert r.cost_basis == "list" and r.stop_reason == "end_turn"

    def test_activity_trace_has_tool_calls_and_results(self, tmp_path, fake):
        fake({"work:triage": {"tools": ["Read", "Grep"]}})
        r = call_agent(config(tmp_path), PROMPT, tools=READ_TOOLS, schema=SCHEMA)
        assert [x["kind"] for x in r.trace] == ["tool", "result", "tool", "result"]
        assert r.trace[0]["name"] == "Read" and r.trace[3]["text"] == "Grep 결과"

    def test_old_single_json_output_still_parses_without_usage(self, tmp_path, fake):
        raw = {"type": "result", "is_error": False, "result": json.dumps({"summary": "옛 출력"}), "total_cost_usd": 0.5}
        fake({"work:triage": {"stdout": json.dumps(raw)}})
        r = call_agent(config(tmp_path), PROMPT, tools=READ_TOOLS, schema=SCHEMA)
        assert r.cost_usd == 0.5 and r.usage["inputTokens"] == 0 and r.models == [] and r.cost_basis == "unknown" and r.trace == []
