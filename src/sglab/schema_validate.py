"""파일 단위 JSON Schema(2020-12) 검증. (SPEC §1: 스키마가 필드 타입과 단일 파일 제약을 정의)

스키마 파일에는 `$id` 가 없고 `common.schema.json#/$defs/...` 같은 **상대 참조**로 서로를 가리킨다.
그래서 메모리에서만 `$id` 를 붙여 레지스트리에 등록한다. 원본 JSON 은 수정하지 않는다.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError, best_match
from referencing import Registry, Resource as RefResource
from referencing.jsonschema import DRAFT202012

from .diagnostics import Diagnostic
from .loader import FactoryTree, Resource

SCHEMA_DIR = Path(__file__).parent / "ofs_schemas"
_BASE = "https://sglab.invalid/ofs/0.2.0/"

_HINTS = {
    "additionalProperties": "스펙의 코어 객체는 알 수 없는 키를 거부합니다. 확장은 'x-' 접두 키만 허용됩니다(SPEC §1).",
}


@lru_cache(maxsize=1)
def _schemas() -> tuple[Registry, dict[str, dict]]:
    docs = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in SCHEMA_DIR.glob("*.schema.json")}
    with_ids = {name: {**doc, "$id": _BASE + name} for name, doc in docs.items()}
    registry = Registry().with_resources(
        (_BASE + name, RefResource.from_contents(doc, default_specification=DRAFT202012))
        for name, doc in with_ids.items()
    )
    return registry, with_ids


def _pointer(error: ValidationError) -> str:
    return "".join(f"/{part}" for part in error.absolute_path)


def _describe(error: ValidationError) -> str:
    message = error.message
    if len(message) > 300:  # 큰 인스턴스가 통째로 메시지에 들어가는 것을 방지
        message = message[:300] + " …"
    if error.validator in ("anyOf", "oneOf") and error.context:
        cause = best_match(error.context)
        if cause is not None:
            where = _pointer(cause) or "(같은 위치)"
            message += f" 가장 가까운 원인: {cause.message[:200]} @ {where}"
    hint = _HINTS.get(str(error.validator))
    return f"{message} — {hint}" if hint else message


def validate_resource(resource: Resource) -> list[Diagnostic]:
    """리소스 하나를 자기 스키마로 검증한다. 스키마가 없는 종류는 건너뛴다."""
    if resource.schema is None:
        return []
    registry, schemas = _schemas()
    validator = Draft202012Validator(schemas[resource.schema], registry=registry)
    errors = sorted(validator.iter_errors(resource.data), key=lambda e: (list(map(str, e.absolute_path)), e.message))
    return [
        Diagnostic(
            "error",
            f"schema.{error.validator}",
            _describe(error),
            file=resource.path,
            pointer=_pointer(error),
            spec="§1",
        )
        for error in errors
    ]


def validate_schemas(tree: FactoryTree) -> list[Diagnostic]:
    out: list[Diagnostic] = []
    for resource in tree.resources:
        out.extend(validate_resource(resource))
    return out
