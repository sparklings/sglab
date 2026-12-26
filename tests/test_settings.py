"""환경설정(E3, D52): 프로필 저장·검증·해석. 키 값은 어떤 파일에도 쓰지 않고 환경 변수 **이름**만 적는다.

대상: sglab.settings (load/save/upsert/remove/use/validate_profile/resolve/describe).
"""

from __future__ import annotations

import json

import pytest

from sglab.settings import (
    Profile,
    Settings,
    SettingsError,
    claude_root,
    describe,
    load,
    remove,
    resolve,
    save,
    settings_path,
    upsert,
    use,
    validate_profile,
)

FREE = Profile(name="freellm", model="claude-sonnet-4-5", base_url="http://127.0.0.1:31415/v1", api_key_env="FREELLMAPI_KEY", cost_mode="free")


def test_missing_file_gives_default_profile(tmp_path):
    s = load(tmp_path / "none.json")
    assert s.active == "default" and list(s.profiles) == ["default"] and s.profiles["default"].backend == "claude"


def test_roundtrip_and_file_has_no_secret_value(tmp_path, monkeypatch):
    monkeypatch.setenv("FREELLMAPI_KEY", "freellmapi-비밀값")
    p = tmp_path / ".sglab" / "settings.json"
    s = load(p)
    upsert(s, FREE)
    use(s, "freellm")
    save(s, p)
    text = p.read_text(encoding="utf-8")
    assert "비밀값" not in text and "FREELLMAPI_KEY" in text  # 이름만 적는다
    again = load(p)
    assert again.active == "freellm" and again.profiles["freellm"] == FREE


def test_settings_path_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("SGLAB_SETTINGS", str(tmp_path / "x.json"))
    assert settings_path() == tmp_path / "x.json"


def test_corrupt_file_is_a_settings_error(tmp_path):
    p = tmp_path / "s.json"
    p.write_text("{깨짐", encoding="utf-8")
    with pytest.raises(SettingsError, match="읽을 수 없습니다"):
        load(p)


class TestValidate:
    def test_good_profile_has_no_errors(self):
        assert validate_profile(FREE) == []

    @pytest.mark.parametrize("name", ["", "a b", "한글", "x" * 41, "../x"])
    def test_bad_names(self, name):
        assert validate_profile(Profile(name=name))

    def test_key_value_pasted_into_env_name_is_rejected(self):
        errs = validate_profile(Profile(name="p", base_url="http://127.0.0.1:1", api_key_env="freellmapi-0a280f02a5888d9b"))
        assert any("환경 변수 이름" in e for e in errs)

    def test_base_url_rules(self):
        assert validate_profile(Profile(name="p", base_url="ftp://x", api_key_env="K"))
        assert validate_profile(Profile(name="p", base_url="http://user:pw@host", api_key_env="K"))  # 자격 증명을 주소에 넣지 않는다
        assert validate_profile(Profile(name="p", base_url="http://h/?key=1", api_key_env="K"))
        assert validate_profile(Profile(name="p", base_url="http://h"))  # 주소에는 키 환경 변수가 필요하다

    def test_unknown_backend_and_cost_mode(self):
        assert any("백엔드" in e for e in validate_profile(Profile(name="p", backend="nope")))
        assert any("비용" in e for e in validate_profile(Profile(name="p", cost_mode="cheap")))

    def test_upsert_rejects_invalid(self):
        with pytest.raises(SettingsError):
            upsert(Settings.default(), Profile(name="bad name"))


class TestMutate:
    def test_use_unknown_and_remove_rules(self):
        s = Settings.default()
        upsert(s, FREE)
        with pytest.raises(SettingsError, match="없는 프로필"):
            use(s, "nope")
        use(s, "freellm")
        remove(s, "freellm")
        assert s.active == "default" and "freellm" not in s.profiles  # 활성 프로필을 지우면 기본으로 돌아간다
        with pytest.raises(SettingsError, match="기본 프로필"):
            remove(s, "default")
        with pytest.raises(SettingsError, match="없는 프로필"):
            remove(s, "nope")


class TestResolve:
    def test_default_profile_adds_no_env(self):
        r = resolve(Profile(name="default"), {})
        assert r.env == {} and r.backend == "claude" and r.cost_mode == "reported" and r.model is None

    def test_proxy_profile_maps_to_anthropic_env_and_strips_v1(self):
        r = resolve(FREE, {"FREELLMAPI_KEY": "k-값"})
        assert r.env == {"ANTHROPIC_BASE_URL": "http://127.0.0.1:31415", "ANTHROPIC_AUTH_TOKEN": "k-값"}
        assert r.model == "claude-sonnet-4-5" and r.cost_mode == "free" and r.profile == "freellm"

    def test_missing_env_var_is_a_clear_error_without_leaking(self):
        with pytest.raises(SettingsError, match="FREELLMAPI_KEY"):
            resolve(FREE, {})

    def test_claude_root(self):
        assert claude_root("http://h:1/v1/") == "http://h:1" and claude_root("https://h/api") == "https://h/api"

    def test_describe_names_the_destination_but_not_the_key(self):
        text = describe(FREE)
        assert "127.0.0.1:31415" in text and "FREELLMAPI_KEY" in text and "무료" in text


def test_profile_dict_roundtrip_ignores_unknown_keys():
    p = Profile.from_dict("p", {"backend": "claude", "model": "m", "extra": 1})
    assert p.model == "m" and json.dumps(p.to_dict())
    assert isinstance(Settings(active="p", profiles={"p": p}), Settings)
