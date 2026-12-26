"""`sglab settings` 와 `run --profile`(E3, D52). 실제 claude 는 부르지 않는다(가짜 claude).

대상: cli._cmd_settings, cli._select_profile, run 의 meta.json·확인 문구·호출 환경.
"""

from __future__ import annotations

import json
from pathlib import Path

from test_resume import resume_args  # noqa: F401
from test_run import SHORT, cli, stub  # noqa: F401  (stub 은 픽스처)

from sglab.cli import main
from sglab.settings import settings_path

SECRET = "freellmapi-비밀값-없어야함"


def set_free(capsys=None):
    return main(["settings", "set", "freellm", "--model", "claude-sonnet-4-5", "--base-url", "http://127.0.0.1:31415/v1",
                 "--api-key-env", "FREELLM_TEST_KEY", "--cost-mode", "free"])


class TestSettingsCommand:
    def test_set_list_use_remove_and_file_has_no_secret(self, capsys, monkeypatch):
        monkeypatch.setenv("FREELLM_TEST_KEY", SECRET)
        assert set_free() == 0 and main(["settings", "use", "freellm"]) == 0
        capsys.readouterr()
        assert main(["settings", "list", "--format", "json"]) == 0
        rows = json.loads(capsys.readouterr().out)
        assert {r["name"]: r["active"] for r in rows} == {"default": False, "freellm": True}
        text = settings_path().read_text(encoding="utf-8")
        assert SECRET not in text and "FREELLM_TEST_KEY" in text
        assert main(["settings", "remove", "freellm"]) == 0
        capsys.readouterr()
        assert main(["settings", "list", "--format", "json"]) == 0
        assert [r["name"] for r in json.loads(capsys.readouterr().out)] == ["default"]

    def test_key_value_in_env_name_is_refused_and_nothing_is_written(self, capsys):
        code = main(["settings", "set", "p", "--base-url", "http://127.0.0.1:1", "--api-key-env", "freellmapi-0a28-키값"])
        assert code == 2 and "환경 변수 이름" in capsys.readouterr().err and not settings_path().exists()

    def test_unknown_profile_and_missing_name(self, capsys):
        assert main(["settings", "use", "nope"]) == 2
        assert main(["settings", "use"]) == 2
        assert "프로필 이름이 필요" in capsys.readouterr().err

    def test_detect_runs_without_error(self, capsys):
        assert main(["settings", "detect", "--format", "json"]) == 0
        assert {a["name"] for a in json.loads(capsys.readouterr().out)} >= {"claude", "opencode"}


class TestRunWithProfile:
    def _calls(self, log: Path) -> list[dict]:
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def test_profile_env_reaches_agent_and_costs_are_free(self, tmp_path, stub, monkeypatch, capsys):
        log = stub(SHORT)
        monkeypatch.setenv("FAKE_CLAUDE_ENV", "ANTHROPIC_BASE_URL,ANTHROPIC_AUTH_TOKEN")
        monkeypatch.setenv("FREELLM_TEST_KEY", "k-test-123")
        set_free()
        capsys.readouterr()
        assert main(cli(tmp_path, "--yes", "--profile", "freellm", "--format", "json")) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["run"]["totalCostUsd"] == 0.0 and out["run"]["costBasis"] == "free"
        first = self._calls(log)[0]
        assert first["env"] == {"ANTHROPIC_BASE_URL": "http://127.0.0.1:31415", "ANTHROPIC_AUTH_TOKEN": "k-test-123"}
        assert first["argv"][first["argv"].index("--model") + 1] == "claude-sonnet-4-5"  # 프로필의 모델
        (run_dir,) = (tmp_path / "runs").iterdir()
        meta = (run_dir / "meta.json").read_text(encoding="utf-8")
        assert "k-test-123" not in meta and json.loads(meta)["profile"] == "freellm"
        call = json.loads((run_dir / "01-triage-work.json").read_text(encoding="utf-8"))
        assert call["profile"] == "freellm" and call["costUsd"] == 0.0 and call["listCostUsd"] > 0 and "k-test-123" not in json.dumps(call)

    def test_missing_key_env_stops_before_running(self, tmp_path, stub, monkeypatch, capsys):
        log = stub(SHORT)
        monkeypatch.delenv("FREELLM_TEST_KEY", raising=False)
        set_free()
        assert main(cli(tmp_path, "--yes", "--profile", "freellm")) == 2
        assert "FREELLM_TEST_KEY" in capsys.readouterr().err and not log.exists()

    def test_unknown_profile_is_refused(self, tmp_path, stub, capsys):
        stub(SHORT)
        assert main(cli(tmp_path, "--yes", "--profile", "nope")) == 2
        assert "없는 프로필" in capsys.readouterr().err

    def test_confirmation_names_destination(self, tmp_path, stub, monkeypatch, capsys):
        stub(SHORT)
        monkeypatch.setenv("FREELLM_TEST_KEY", "k")
        set_free()
        main(cli(tmp_path, "--yes", "--profile", "freellm"))
        err = capsys.readouterr().err
        assert "127.0.0.1:31415" in err and "프로필 freellm" in err and "FREELLM_TEST_KEY" in err and "k\n" not in err

    def test_active_profile_is_used_and_resume_keeps_the_first_profile(self, tmp_path, stub, monkeypatch, capsys):
        log = stub({**SHORT, "work:triage": {"exit": 3, "stderr": "boom"}})
        monkeypatch.setenv("FAKE_CLAUDE_ENV", "ANTHROPIC_BASE_URL")
        monkeypatch.setenv("FREELLM_TEST_KEY", "k")
        set_free()
        main(["settings", "use", "freellm"])
        assert main(cli(tmp_path, "--yes")) == 1  # 활성 프로필로 실패한 실행
        main(["settings", "use", "default"])  # 그 사이에 설정을 바꿔도
        stub(SHORT)
        capsys.readouterr()
        assert main(resume_args(tmp_path, "--yes")) == 0
        assert [c["env"] for c in self._calls(log)] == [{"ANTHROPIC_BASE_URL": "http://127.0.0.1:31415"}] * len(self._calls(log))  # 이어하기도 처음 프로필
