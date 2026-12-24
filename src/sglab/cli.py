"""명령줄: `sglab validate <팩토리 루트>`.

종료 코드(Warp 의 검증 스크립트와 같은 관례):
  0  오류 없음 (--strict 이면 경고도 없음)
  1  검증 오류 발견
  2  검증을 수행하지 못함(경로 오류 등)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .validate import validate_factory


def _cmd_validate(args: argparse.Namespace) -> int:
    try:
        result = validate_factory(args.root)
    except FileNotFoundError as err:
        print(f"검증하지 못했습니다: {err}", file=sys.stderr)
        return 2

    shown = [d for d in result.diagnostics if args.verbose or d.severity != "info"]
    errors, warnings, infos = result.count("error"), result.count("warning"), result.count("info")

    if args.format == "json":
        payload = {
            "root": str(result.tree.root),
            "summary": {"errors": errors, "warnings": warnings, "infos": infos},
            "diagnostics": [d.to_dict() for d in shown],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for diag in shown:
            print(diag.format())
            print()
        hidden = infos if not args.verbose else 0
        tail = f" (정보 {hidden}건은 -v 로 표시)" if hidden else ""
        print(f"오류 {errors}, 경고 {warnings}, 정보 {infos}{tail}  — {result.tree.root}")

    if errors or (args.strict and warnings):
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sglab", description="Open Factory Spec v0.2.0 학습용 검증기")
    sub = parser.add_subparsers(dest="command", required=True)
    v = sub.add_parser("validate", help="팩토리 디렉터리를 검증한다")
    v.add_argument("root", type=Path, help="factory.yaml 이 있는 디렉터리")
    v.add_argument("--format", choices=["text", "json"], default="text")
    v.add_argument("--strict", action="store_true", help="경고도 실패로 취급")
    v.add_argument("-v", "--verbose", action="store_true", help="정보(info) 진단도 표시")
    v.set_defaults(func=_cmd_validate)
    return parser


def main(argv: list[str] | None = None) -> int:
    # Windows 콘솔 기본 코드페이지(cp949 등)에서도 한글과 § 가 깨지지 않게 한다.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
