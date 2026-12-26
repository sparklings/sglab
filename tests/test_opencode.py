"""opencode 백엔드(E4, D53): 명령·격리 환경·권한 규칙·구조화 응답·사용량 매핑. 실제 opencode 는 부르지 않는다(가짜 opencode).

대상: sglab.opencode, trace.opencode_trace/opencode_usage, settings 의 opencode 프로필 해석.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from sglab.agent import READ_TOOLS, AgentConfig, AgentError, tools_for_role
from sglab.backends import call_backend
from sglab.opencode import KEY_ENV, build_command, extract_json, model_ref, permission_rules
from sglab.settings import Profile, SettingsError, resolve, validate_profile
from sglab.trace import opencode_trace, opencode_usage

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_opencode.py"
SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}
JSON_TEXT = '```json\n{"summary": "끝냈다"}\n```'
READ_ALLOWED = {(a, "*") for a in ("read", "glob", "grep", "list")}


def config(tmp_path, **kw) -> AgentConfig:
    kw.setdefault("model", "auto")
    kw.setdefault("base_url", "http://127.0.0.1:31415/v1")
    return AgentConfig(workdir=tmp_path / "ws", command=(sys.executable, str(FAKE)), backend="opencode", state_dir=tmp_path / "oc", **kw)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    log = tmp_path / "calls.jsonl"

    def install(*calls: dict) -> Path:
        path = tmp_path / "script.json"
        path.write_text(json.dumps({"calls": list(calls)}, ensure_ascii=False), encoding="utf-8")
        monkeypatch.setenv("FAKE_OPENCODE_SCRIPT", str(path))
        monkeypatch.setenv("FAKE_OPENCODE_LOG", str(log))
        return log

    return install


def calls(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def allowed(rules: list[dict]) -> set[tuple[str, str]]:
    return {(r["action"], r["resource"]) for r in rules if r["effect"] == "allow"}


class TestRules:
    def test_implement_gets_edit_and_allowed_shell_only(self, tmp_path):
        rules = permission_rules(config(tmp_path), tools_for_role("implement"), None)
        assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}  # 전체 거부가 기본값
        got = allowed(rules)
        assert {("read", "*"), ("glob", "*"), ("grep", "*"), ("edit", "*"), ("shell", "uv run pytest*"), ("shell", "uv sync*")} <= got
        assert not any(a in ("webfetch", "websearch", "task", "execute") for a, _ in got)

    def test_review_has_pytest_only_and_no_edit(self, tmp_path):
        got = allowed(permission_rules(config(tmp_path), tools_for_role("review"), None))
        assert ("shell", "uv run pytest*") in got and ("shell", "uv sync*") not in got and ("edit", "*") not in got

    def test_unknown_role_is_read_only_and_plan_mode_drops_edit_and_shell(self, tmp_path):
        assert allowed(permission_rules(config(tmp_path), tools_for_role(None), None)) == READ_ALLOWED
        assert allowed(permission_rules(config(tmp_path), tools_for_role("implement"), "plan")) == READ_ALLOWED


class TestCommand:
    def test_command_flags_and_prompt_is_never_in_argv(self, tmp_path):
        cmd = build_command(config(tmp_path))
        i = cmd.index("run")
        assert cmd[i:i + 6] == ["run", "--format", "json", "--standalone", "--auto", "--archived"]
        assert cmd[cmd.index("--agent") + 1] == "build" and cmd[cmd.index("-m") + 1] == "sglab/auto"
        assert "-s" not in cmd and build_command(config(tmp_path), "ses_1")[-2:] == ["-s", "ses_1"]

    def test_model_ref(self, tmp_path):
        assert model_ref(config(tmp_path, model="qwen/qwen3.8-27b")) == "sglab/qwen/qwen3.8-27b"
        assert model_ref(config(tmp_path, base_url=None, model="freellmapi/auto")) == "freellmapi/auto"
        with pytest.raises(AgentError, match="모델이 필요"):
            model_ref(config(tmp_path, model=None))


class TestCall:
    def test_structured_response_usage_models_and_trace(self, tmp_path, fake):
        log = fake({"text": JSON_TEXT, "tools": [{"tool": "read", "input": {"path": "a.txt"}, "output": "1: hi"}], "cost": 0.0})
        r = call_backend(config(tmp_path), "# 현재 단계: triage\n요청", tools=READ_TOOLS, schema=SCHEMA, system_prompt="시스템 지침")
        assert r.structured == {"summary": "끝냈다"} and r.turns == 1 and r.stop_reason == "stop" and r.session_id == "ses_fake"
        assert r.usage == {"inputTokens": 100, "outputTokens": 20, "cacheReadTokens": 5, "cacheCreationTokens": 2, "thinkingTokens": 3,
                           "webSearchRequests": 0, "webFetchRequests": 0}
        assert r.models[0]["model"] == "sglab/auto" and r.models[0]["provider"] == "sglab" and r.cost_basis == "unknown"
        assert [x["kind"] for x in r.trace] == ["tool", "result", "text"] and r.trace[0]["name"] == "read"
        (call,) = calls(log)
        msg = call["message"]  # 시스템·사용자·스키마가 모두 stdin 으로 간다
        assert "# 지침\n시스템 지침" in msg and "# 현재 단계: triage" in msg and '"required"' in msg
        assert Path(call["cwd"]).resolve() == (tmp_path / "ws").resolve()

    def test_isolated_environment_and_provider_definition(self, tmp_path, fake):
        log = fake({"text": JSON_TEXT})
        call_backend(config(tmp_path, env={KEY_ENV: "k-비밀-아님"}), "p", tools=tools_for_role("implement"), schema=SCHEMA)
        (call,) = calls(log)
        env = call["env"]
        assert env["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1" and env[KEY_ENV] == "k-비밀-아님"
        for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
            assert Path(env[var]).resolve().is_relative_to((tmp_path / "oc").resolve())  # sglab 전용 폴더로 격리
        conf = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        provider = conf["providers"]["sglab"]
        assert provider["settings"] == {"baseURL": "http://127.0.0.1:31415/v1"} and provider["env"] == [KEY_ENV]
        assert "k-비밀-아님" not in env["OPENCODE_CONFIG_CONTENT"]  # 설정 내용에는 키가 없다
        assert conf["model"] == "sglab/auto" and conf["permissions"][0]["effect"] == "deny"

    def test_without_base_url_the_users_own_config_is_kept(self, tmp_path, fake):
        log = fake({"text": JSON_TEXT})
        call_backend(config(tmp_path, base_url=None, model="freellmapi/auto"), "p", tools=READ_TOOLS, schema=SCHEMA)
        (call,) = calls(log)
        assert "XDG_CONFIG_HOME" not in call["env"] and "providers" not in json.loads(call["env"]["OPENCODE_CONFIG_CONTENT"])
        assert call["argv"][call["argv"].index("-m") + 1] == "freellmapi/auto"

    def test_wrong_format_is_repaired_once_in_the_same_session_and_usage_is_summed(self, tmp_path, fake):
        log = fake({"text": "다 했어요(JSON 아님)"}, {"text": JSON_TEXT})
        r = call_backend(config(tmp_path), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert r.structured == {"summary": "끝냈다"} and r.turns == 2 and r.usage["inputTokens"] == 200
        first, second = calls(log)
        assert "-s" not in first["argv"] and second["argv"][second["argv"].index("-s") + 1] == "ses_fake"
        assert "형식에 맞지 않습니다" in second["message"] and "찾지 못했습니다" in second["message"]

    def test_missing_required_key_is_repaired_then_fails_with_agent_error(self, tmp_path, fake):
        fake({"text": '```json\n{"other": 1}\n```'})
        with pytest.raises(AgentError, match="JSON 형식이 아닙니다") as err:
            call_backend(config(tmp_path), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.status == "agent-error"

    def test_permission_denials_are_collected(self, tmp_path, fake):
        fake({"text": JSON_TEXT, "tools": [
            {"tool": "shell", "status": "error", "input": {"command": "echo hi > c.txt"}, "error": "Permission denied: shell"},
            {"tool": "read", "status": "error", "input": {"path": "C:\\Windows\\win.ini"}, "error": "Permission denied: external_directory"},
            {"tool": "read", "status": "error", "input": {"path": "x"}, "error": "File not found"}]})
        r = call_backend(config(tmp_path), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert r.denials == ["shell echo hi > c.txt", "read C:\\Windows\\win.ini"]  # 권한 거부만(일반 오류는 아님)
        assert [x["error"] for x in r.trace if x["kind"] == "result"] == [True, True, True]

    def test_cost_is_summed_and_basis_is_reported(self, tmp_path, fake):
        fake({"text": JSON_TEXT, "cost": 0.0123})
        r = call_backend(config(tmp_path), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert r.cost_usd == 0.0123 and r.cost_basis == "reported" and r.list_cost_usd == 0.0

    def test_free_mode_keeps_the_reported_amount_only_as_reference(self, tmp_path, fake):
        fake({"text": JSON_TEXT, "cost": 0.5})
        r = call_backend(config(tmp_path, cost_mode="free"), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert r.cost_usd == 0.0 and r.cost_basis == "free" and r.list_cost_usd == 0.5 and r.models[0]["listCostUsd"] == 0.5

    @pytest.mark.parametrize("resp,match", [
        ({"exit": 3, "stderr": "boom"}, "종료 코드 3"),
        ({"raw": "안녕하세요"}, "JSON 이 아닙니다"),
        ({"error": {"name": "ProviderError", "message": "401"}, "text": ""}, "오류를 보고"),
    ])
    def test_failures_are_agent_errors(self, tmp_path, fake, resp, match):
        fake(resp)
        with pytest.raises(AgentError, match=match) as err:
            call_backend(config(tmp_path), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.status == "agent-error"

    def test_failed_call_keeps_the_reported_step_cost(self, tmp_path, fake):
        fake({"error": {"name": "ProviderError", "message": "401"}, "text": "", "cost": 0.25})  # step_finish 가 금액을 보고했다
        with pytest.raises(AgentError) as err:
            call_backend(config(tmp_path), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.cost_usd == pytest.approx(0.25) and err.value.usage["inputTokens"] == 100

    def test_failed_call_without_a_step_report_is_unknown(self, tmp_path, fake):
        fake({"exit": 3, "stderr": "boom"})
        with pytest.raises(AgentError) as err:
            call_backend(config(tmp_path), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.cost_usd is None

    def test_free_mode_failure_costs_nothing(self, tmp_path, fake):
        fake({"error": {"name": "X", "message": "m"}, "text": "", "cost": 0.25})
        with pytest.raises(AgentError) as err:
            call_backend(config(tmp_path, cost_mode="free"), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.cost_usd == 0.0

    def test_timeout_kills_the_process(self, tmp_path, fake):
        fake({"sleep": 30})
        with pytest.raises(AgentError) as err:
            call_backend(config(tmp_path, timeout_s=1), "p", tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.status == "agent-timeout"

    def test_missing_command_and_overlong_system_prompt(self, tmp_path):
        cfg = AgentConfig(workdir=tmp_path / "ws", command=("no-such-opencode-xyz",), backend="opencode", model="auto", base_url="http://h/v1")
        with pytest.raises(AgentError) as err:
            call_backend(cfg, "p", tools=READ_TOOLS, schema=SCHEMA)
        assert err.value.status == "agent-not-found"
        with pytest.raises(AgentError, match="너무 깁니다"):
            call_backend(config(tmp_path), "p", tools=READ_TOOLS, schema=SCHEMA, system_prompt="가" * 25_000)


class TestExtractJson:
    @pytest.mark.parametrize("text,expected", [
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('설명입니다\n```\n{"a": 2}\n```\n끝', {"a": 2}),
        ('{"a": 3}', {"a": 3}),
        ('앞 말 {"a": 4, "b": {"c": 1}} 뒷말', {"a": 4, "b": {"c": 1}}),
        ('```json\n{"a": 1}\n```\n그리고\n```json\n{"a": 5}\n```', {"a": 5}),  # 마지막 블록이 이긴다
    ])
    def test_forms(self, text, expected):
        assert extract_json(text) == expected

    @pytest.mark.parametrize("text", ["", "JSON 없음", "[1, 2]", "```json\n{깨짐\n```"])
    def test_none(self, text):
        assert extract_json(text) is None


class TestTraceHelpers:
    def test_usage_sums_all_steps(self):
        ev = [{"type": "step_finish", "part": {"reason": "tool-calls", "cost": 0.1, "tokens": {"input": 10, "output": 2, "reasoning": 1, "cache": {"read": 4, "write": 1}}}},
              {"type": "step_finish", "part": {"reason": "stop", "cost": 0.2, "tokens": {"input": 5, "output": 3, "reasoning": 0, "cache": {"read": 6, "write": 0}}}}]
        usage, cost, steps, reason = opencode_usage(ev)
        assert (usage["inputTokens"], usage["outputTokens"], usage["thinkingTokens"], usage["cacheReadTokens"], usage["cacheCreationTokens"]) == (15, 5, 1, 10, 1)
        assert round(cost, 3) == 0.3 and steps == 2 and reason == "stop"

    def test_trace_truncates_and_caps(self):
        ev = [{"type": "tool_use", "part": {"partID": "p", "tool": "read", "state": {"status": "completed", "input": {}, "output": "x" * 5000}}}]
        t = opencode_trace(ev)
        assert t[1]["kind"] == "result" and len(t[1]["text"]) < 1600 and "생략" in t[1]["text"]
        many = [{"type": "text", "part": {"text": "t"}}] * 500
        assert len(opencode_trace(many)) == 401


class TestProfile:
    def test_opencode_profile_with_url_maps_key_to_fixed_env_and_openai_base(self):
        p = Profile(name="oc", backend="opencode", model="auto", base_url="http://127.0.0.1:31415", api_key_env="OC_KEY", cost_mode="free")
        assert validate_profile(p) == []
        r = resolve(p, {"OC_KEY": "값"})
        assert r.env == {"SGLAB_OPENCODE_API_KEY": "값"} and r.base_url == "http://127.0.0.1:31415/v1" and r.backend == "opencode"

    def test_opencode_needs_a_model_and_provider_form_without_url(self):
        assert any("모델이 필요" in e for e in validate_profile(Profile(name="oc", backend="opencode")))
        assert any("제공자/모델" in e for e in validate_profile(Profile(name="oc", backend="opencode", model="auto")))
        assert validate_profile(Profile(name="oc", backend="opencode", model="freellmapi/auto")) == []
        r = resolve(Profile(name="oc", backend="opencode", model="freellmapi/auto"), {})
        assert r.env == {} and r.base_url is None

    @pytest.mark.parametrize("model", ["a b", "x&calc", "a|b", "$(x)", 'a"b', "한글", "x" * 101])
    def test_model_names_with_shell_metacharacters_are_rejected(self, model):
        assert any("모델 이름" in e for e in validate_profile(Profile(name="p", model=model)))

    def test_missing_key_env_still_refuses(self):
        with pytest.raises(SettingsError, match="OC_KEY"):
            resolve(Profile(name="oc", backend="opencode", model="auto", base_url="http://h", api_key_env="OC_KEY"), {})


class TestRunWithOpencodeProfile:
    """설정 → `run --profile` → 백엔드 → 기록까지(가짜 opencode)."""

    def test_cli_runs_stages_through_opencode_and_records_free_cost(self, tmp_path, monkeypatch, capsys):
        from test_run import FakeTools, cli  # noqa: PLC0415

        from sglab.cli import main  # noqa: PLC0415

        tools = FakeTools()
        monkeypatch.setattr("sglab.executor.run_verify", tools.verify)
        monkeypatch.setattr("sglab.executor.make_release", tools.release)
        monkeypatch.setenv("SGLAB_AGENT_COMMAND", json.dumps([sys.executable, str(FAKE)]))
        monkeypatch.setenv("OC_TEST_KEY", "k-test-oc")
        monkeypatch.chdir(tmp_path)  # .sglab/opencode 가 임시 폴더 아래에 생기게
        script = tmp_path / "script.json"
        reply = lambda d: {"text": "```json\n" + json.dumps(d, ensure_ascii=False) + "\n```", "cost": 0.3}  # noqa: E731
        script.write_text(json.dumps({"calls": [reply({"summary": "단순 질문", "next": "handoff"}), reply({"summary": "답변함"})]}), encoding="utf-8")
        log = tmp_path / "oc-calls.jsonl"
        monkeypatch.setenv("FAKE_OPENCODE_SCRIPT", str(script))
        monkeypatch.setenv("FAKE_OPENCODE_LOG", str(log))
        assert main(["settings", "set", "oc", "--backend", "opencode", "--model", "auto", "--base-url", "http://127.0.0.1:31415",
                     "--api-key-env", "OC_TEST_KEY", "--cost-mode", "free"]) == 0
        capsys.readouterr()
        assert main(cli(tmp_path, "--yes", "--profile", "oc", "--format", "json")) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["status"] == "completed" and out["run"]["totalCostUsd"] == 0.0 and out["run"]["costBasis"] == "free"
        recorded = calls(log)
        assert len(recorded) == 2 and recorded[0]["env"]["SGLAB_OPENCODE_API_KEY"] == "k-test-oc"
        assert recorded[0]["argv"][recorded[0]["argv"].index("-m") + 1] == "sglab/auto"
        (run_dir,) = (tmp_path / "runs").iterdir()
        call = json.loads((run_dir / "01-triage-work.json").read_text(encoding="utf-8"))
        assert call["backend"] == "opencode" and call["profile"] == "oc" and call["listCostUsd"] == 0.3 and call["costUsd"] == 0.0
        assert "k-test-oc" not in json.dumps(call) and "k-test-oc" not in (run_dir / "meta.json").read_text(encoding="utf-8")
