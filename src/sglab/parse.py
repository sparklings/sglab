"""SPEC §3 파일 형식 파서.

- YAML 파일: UTF-8, 단일 매핑 문서, **중복 키 거부**.
- Markdown + frontmatter: `---` 펜스로 감싼 YAML 매핑 뒤에 원문 본문.
- 줄바꿈은 CRLF/CR -> LF 로 정규화한다.

ruamel.yaml 을 쓰는 이유: PyYAML 은 중복 키를 조용히 덮어쓴다.
ruamel 의 기본 로더는 `DuplicateKeyError` 를 낸다. SPEC §3 이 요구하는 동작과 같다.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.constructor import DuplicateKeyError
from ruamel.yaml.error import MarkedYAMLError, YAMLError

from .diagnostics import OfsParseError

_FENCE = "---"


@dataclass(frozen=True)
class MarkdownDoc:
    frontmatter: dict[str, Any]
    body: str


def normalize_newlines(text: str) -> str:
    """CRLF/CR 을 LF 로 바꾸고, 있으면 UTF-8 BOM 을 제거한다. (SPEC §3: SHOULD)"""
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _make_yaml() -> YAML:
    # typ="safe": 임의 Python 객체 생성을 막는다. pure=True: C 확장 없이도 동일하게 동작.
    # ruamel 기본값은 YAML 1.2 이다(yes/no 는 불리언이 아니다).
    return YAML(typ="safe", pure=True)


def _line_of(err: MarkedYAMLError, offset: int = 0) -> int | None:
    mark = err.problem_mark or err.context_mark
    return None if mark is None else mark.line + 1 + offset


def _load(text: str, line_offset: int) -> Any:
    try:
        return _make_yaml().load(text)
    except DuplicateKeyError as err:
        raise OfsParseError(
            "parse.duplicate-key",
            # err 전체 문자열에는 "<unicode string>" 같은 내부 위치 표기가 섞이므로 problem 만 쓴다.
            f"중복된 키가 있습니다(SPEC §3은 거부를 요구). {err.problem}",
            _line_of(err, line_offset),
        ) from err
    except MarkedYAMLError as err:
        raise OfsParseError(
            "parse.yaml-syntax", f"YAML 문법 오류: {_first_line(err)}", _line_of(err, line_offset)
        ) from err
    except YAMLError as err:  # 위치 정보가 없는 나머지 YAML 오류
        raise OfsParseError("parse.yaml-syntax", f"YAML 오류: {err}") from err


def _first_line(err: Exception) -> str:
    return " ".join(str(err).split())[:200]


def _to_json_model(value: Any, path: str = "") -> Any:
    """JSON 데이터 모델로 변환한다. 스키마(JSON Schema)가 검증할 수 있는 형태여야 하기 때문이다.

    - 매핑 키는 문자열이어야 한다.
    - 날짜/시각은 ISO 문자열로 바꾼다(스키마는 JSON 에 날짜 타입이 없다).
    """
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise OfsParseError(
                    "parse.non-string-key",
                    f"{path or '/'} 에 문자열이 아닌 키 {key!r}({type(key).__name__})가 있습니다.",
                )
            out[key] = _to_json_model(item, f"{path}/{key}")
        return out
    if isinstance(value, list):
        return [_to_json_model(item, f"{path}/{i}") for i, item in enumerate(value)]
    if isinstance(value, (_dt.datetime, _dt.date)):
        return value.isoformat()
    return value


def parse_yaml_mapping(text: str) -> dict[str, Any]:
    """YAML 파일 전체를 매핑 하나로 파싱한다. (SPEC §3 'YAML files')"""
    data = _load(normalize_newlines(text), 0)
    if not isinstance(data, dict):
        kind = "비어 있음" if data is None else type(data).__name__
        raise OfsParseError(
            "parse.not-a-mapping", f"최상위는 매핑 하나여야 합니다(현재: {kind})."
        )
    return _to_json_model(data)


def parse_markdown(text: str) -> MarkdownDoc:
    """`---` frontmatter + 원문 본문. (SPEC §3 'Markdown files with YAML frontmatter')"""
    lines = normalize_newlines(text).split("\n")
    if lines[0].rstrip() != _FENCE:
        raise OfsParseError(
            "parse.frontmatter-open", "파일은 여는 '---' 펜스로 시작해야 합니다.", 1
        )
    try:
        close = next(i for i in range(1, len(lines)) if lines[i].rstrip() == _FENCE)
    except StopIteration:
        raise OfsParseError(
            "parse.frontmatter-close", "frontmatter를 닫는 '---' 펜스가 없습니다.", 1
        ) from None

    raw = "\n".join(lines[1:close])
    # frontmatter 는 파일의 2번째 줄부터이므로 줄 번호에 +1 한다.
    data = _load(raw, 1)
    if data is None:  # 빈 frontmatter 는 빈 매핑으로 본다(SPEC §3)
        data = {}
    if not isinstance(data, dict):
        raise OfsParseError(
            "parse.not-a-mapping",
            f"frontmatter는 매핑이어야 합니다(현재: {type(data).__name__}).",
            2,
        )
    return MarkdownDoc(_to_json_model(data), "\n".join(lines[close + 1 :]))
