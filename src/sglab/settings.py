"""환경설정: 에이전트 백엔드 프로필. (docs/decisions.md D52)

설정 파일(기본 `.sglab/settings.json`, 환경 변수 `SGLAB_SETTINGS` 로 바꿀 수 있다)에는 **비밀 값을 쓰지 않는다**.
키는 환경 변수의 **이름**(`apiKeyEnv`)만 적고, 실행할 때 그 변수의 값을 읽어 자식 프로세스 환경에만 넘긴다(AGENTS.md 비밀 규칙).
주소에 자격 증명을 넣거나 환경 변수 이름 칸에 키 값을 붙여 넣는 실수는 검증에서 거절한다.

프로필 하나 = 백엔드 + (선택) 모델 + (선택) 호환 프록시 주소·키 환경 변수 + 비용 처리.
Claude Code 를 호환 프록시(예: FreeLLMAPI)에 붙이는 것은 `ANTHROPIC_BASE_URL`·`ANTHROPIC_AUTH_TOKEN` 환경 변수로 한다.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .backends import BACKENDS

SETTINGS_ENV = "SGLAB_SETTINGS"
DEFAULT_NAME = "default"
COST_MODES = ("reported", "free")
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$")  # .cmd 셸 스크립트로 실행될 수 있어 셸 메타문자를 허용하지 않는다
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class SettingsError(Exception):
    pass


def settings_path() -> Path:
    raw = os.environ.get(SETTINGS_ENV)
    return Path(raw) if raw else Path(".sglab") / "settings.json"


@dataclass
class Profile:
    name: str
    backend: str = "claude"
    model: str | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    cost_mode: str = "reported"

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("name")
        return {k: v for k, v in {
            "backend": d["backend"], "model": d["model"], "baseUrl": d["base_url"], "apiKeyEnv": d["api_key_env"], "costMode": d["cost_mode"],
        }.items() if v is not None}

    @classmethod
    def from_dict(cls, name: str, data: Mapping) -> Profile:
        def opt(key: str) -> str | None:
            v = data.get(key)
            return str(v) if v not in (None, "") else None
        return cls(name=name, backend=str(data.get("backend") or "claude"), model=opt("model"), base_url=opt("baseUrl"),
                   api_key_env=opt("apiKeyEnv"), cost_mode=str(data.get("costMode") or "reported"))


@dataclass
class Settings:
    active: str = DEFAULT_NAME
    profiles: dict[str, Profile] = field(default_factory=dict)

    @classmethod
    def default(cls) -> Settings:
        return cls(active=DEFAULT_NAME, profiles={DEFAULT_NAME: Profile(DEFAULT_NAME)})


def load(path: Path | None = None) -> Settings:
    path = path or settings_path()
    if not path.exists():
        return Settings.default()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("객체가 아닙니다")
        profiles = {n: Profile.from_dict(n, p) for n, p in (data.get("profiles") or {}).items() if isinstance(p, dict)}
    except (OSError, ValueError, AttributeError) as err:
        raise SettingsError(f"설정 파일을 읽을 수 없습니다({path}): {err}") from err
    profiles.setdefault(DEFAULT_NAME, Profile(DEFAULT_NAME))
    active = str(data.get("active") or DEFAULT_NAME)
    return Settings(active=active if active in profiles else DEFAULT_NAME, profiles=profiles)


def save(settings: Settings, path: Path | None = None) -> None:
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "active": settings.active, "profiles": {n: p.to_dict() for n, p in settings.profiles.items()}}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)


def validate_profile(p: Profile) -> list[str]:
    errs = []
    if not _NAME.match(p.name or ""):
        errs.append("프로필 이름은 영문·숫자·`-`·`_` 1~40자여야 합니다.")
    if p.backend not in BACKENDS:
        errs.append(f"알 수 없는 백엔드입니다: {p.backend!r} (가능: {', '.join(sorted(BACKENDS))})")
    if p.cost_mode not in COST_MODES:
        errs.append(f"비용 처리는 {' / '.join(COST_MODES)} 중 하나여야 합니다.")
    if p.model is not None and not _MODEL.match(p.model):
        errs.append("모델 이름은 영문·숫자와 `. _ : / @ + -` 만 쓴 100자 이하여야 합니다.")
    if p.backend == "opencode" and p.model is None:
        errs.append("opencode 는 모델이 필요합니다(주소가 없으면 `제공자/모델`, 있으면 모델 id).")
    if p.backend == "opencode" and p.base_url is None and p.model is not None and "/" not in p.model:
        errs.append("주소 없이 opencode 를 쓰려면 모델을 `제공자/모델` 형식으로 적어야 합니다(예: freellmapi/auto).")
    if p.api_key_env is not None and not _ENV_NAME.match(p.api_key_env):
        errs.append("키 칸에는 환경 변수 이름(예: FREELLMAPI_KEY)을 적어야 합니다. 키 값을 붙여 넣지 마세요.")
    if p.base_url is not None:
        u = urlsplit(p.base_url)
        if u.scheme not in ("http", "https") or not u.netloc:
            errs.append("주소는 http:// 또는 https:// 로 시작해야 합니다.")
        elif "@" in u.netloc or u.query or u.fragment:
            errs.append("주소에는 자격 증명·질의·조각을 넣지 마세요(키는 환경 변수로).")
        if p.api_key_env is None:
            errs.append("주소를 쓰려면 키를 담은 환경 변수 이름이 필요합니다.")
    return errs


def upsert(settings: Settings, profile: Profile) -> None:
    errs = validate_profile(profile)
    if errs:
        raise SettingsError(" ".join(errs))
    settings.profiles[profile.name] = profile


def use(settings: Settings, name: str) -> None:
    if name not in settings.profiles:
        raise SettingsError(f"없는 프로필입니다: {name}")
    settings.active = name


def remove(settings: Settings, name: str) -> None:
    if name == DEFAULT_NAME:
        raise SettingsError("기본 프로필은 지울 수 없습니다.")
    if name not in settings.profiles:
        raise SettingsError(f"없는 프로필입니다: {name}")
    del settings.profiles[name]
    if settings.active == name:
        settings.active = DEFAULT_NAME


def openai_base(base_url: str) -> str:
    root = base_url.rstrip("/")
    return root if root.endswith("/v1") else root + "/v1"


def claude_root(base_url: str) -> str:
    """Claude Code 는 `/v1/messages` 를 스스로 붙이므로 OpenAI 호환 주소(`.../v1`)의 끝 `/v1` 은 뗀다."""
    root = base_url.rstrip("/")
    return root[: -len("/v1")] if root.endswith("/v1") else root


@dataclass
class Resolved:
    """프로필을 실행에 쓸 값으로 푼 결과. env 는 비밀 값을 담으므로 기록하지 않는다."""

    profile: str
    backend: str
    model: str | None
    cost_mode: str
    env: dict[str, str] = field(default_factory=dict, repr=False)
    endpoint: str | None = None
    base_url: str | None = None  # opencode 가 제공자 정의에 쓰는 OpenAI 호환 주소(`.../v1`)


def resolve(profile: Profile, environ: Mapping[str, str]) -> Resolved:
    env: dict[str, str] = {}
    base_url = None
    if profile.base_url:
        assert profile.api_key_env, "validate_profile 이 막는다"
        value = environ.get(profile.api_key_env)
        if not value:
            raise SettingsError(f"프로필 '{profile.name}' 의 키 환경 변수 {profile.api_key_env} 가 설정되어 있지 않습니다(서버·터미널을 연 뒤에 설정했다면 다시 시작하세요).")
        if profile.backend == "opencode":  # opencode: sglab 전용 제공자를 정의하고 키는 고정 이름의 환경 변수로 넘긴다
            env = {"SGLAB_OPENCODE_API_KEY": value}
            base_url = openai_base(profile.base_url)
        else:
            env = {"ANTHROPIC_BASE_URL": claude_root(profile.base_url), "ANTHROPIC_AUTH_TOKEN": value}
    return Resolved(profile=profile.name, backend=profile.backend, model=profile.model, cost_mode=profile.cost_mode, env=env,
                    endpoint=profile.base_url, base_url=base_url)


def describe(p: Profile) -> str:
    """실행 확인에 보이는 한 줄. 어디로 무엇이 전송되는지 알린다(키 값은 없다)."""
    parts = [f"백엔드 {p.backend}", f"모델 {p.model or '기본'}"]
    if p.base_url:
        host = urlsplit(p.base_url).netloc
        parts.append(f"엔드포인트 {host}(프롬프트와 작업 내용이 이 주소로 전송됩니다, 키는 환경 변수 {p.api_key_env})")
    if p.cost_mode == "free":
        parts.append("금액은 무료로 처리")
    return " · ".join(parts)
