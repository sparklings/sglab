"""검증 결과(진단) 모델.

검증기는 예외를 던지지 않고 `Diagnostic` 목록을 모아서 돌려준다.
한 번 실행으로 모든 문제를 보여 주기 위해서다. 예외는 "더 진행할 수 없는" 파싱 단계에서만 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Severity = Literal["error", "warning", "info"]

_ORDER = {"error": 0, "warning": 1, "info": 2}


@dataclass(frozen=True)
class Diagnostic:
    severity: Severity
    code: str  # 예: "parse.duplicate-key", "inv.foreman-count"
    message: str
    file: str = ""  # 팩토리 루트 기준 상대 경로(/ 구분)
    pointer: str = ""  # 문서 안 위치. 예: "/blueprint/stages/spec/to"
    line: int | None = None  # 1부터 시작. 알 수 있을 때만
    spec: str = ""  # 근거 SPEC 절. 예: "§5.2". 스펙 밖 확장 검사는 "ext"

    def sort_key(self) -> tuple:
        return (self.file, _ORDER[self.severity], self.line or 0, self.pointer, self.code)

    def format(self) -> str:
        where = self.file or "(팩토리)"
        if self.line:
            where += f":{self.line}"
        if self.pointer:
            where += f" {self.pointer}"
        spec = f" [{self.spec}]" if self.spec else ""
        return f"{self.severity.upper():7} {self.code}{spec}\n        {where}\n        {self.message}"

    def to_dict(self) -> dict:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "file": self.file,
            "pointer": self.pointer,
            "line": self.line,
            "spec": self.spec,
        }


class OfsParseError(Exception):
    """더 진행할 수 없는 파싱 오류. 진단 하나를 담고 있다."""

    def __init__(self, code: str, message: str, line: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.line = line

    def to_diagnostic(self, file: str) -> Diagnostic:
        return Diagnostic("error", self.code, self.message, file=file, line=self.line, spec="§3")
