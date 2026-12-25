"""명령줄: `sglab validate <팩토리 루트>`, `sglab simulate <팩토리 루트> --scenario <파일>`.

종료 코드(Warp 의 검증 스크립트와 같은 관례):
  0  오류 없음 (--strict 이면 경고도 없음) / simulate: end 에 도달
  1  검증 오류 발견 / simulate: end 에 도달하지 못함
  2  검증을 수행하지 못함(경로 오류 등) / simulate: 시나리오·팩토리 입력 오류
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .explore import DEFAULT_LIMIT, explore
from .runtime import POLICIES, Scenario, ScenarioError, simulate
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


def _print_json(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _cmd_simulate(args: argparse.Namespace) -> int:
    if args.scenario is None and args.policy is None:
        print("실행하지 못했습니다: --scenario 또는 --policy 중 하나는 필요합니다.", file=sys.stderr)
        return 2
    try:
        scenario = Scenario.load(args.scenario) if args.scenario else Scenario()
        if args.policy:  # 명령줄 옵션이 시나리오 파일보다 우선
            scenario.policy = args.policy
        if args.max_steps is not None:
            if args.max_steps < 1:
                raise ScenarioError("--max-steps 는 1 이상의 정수여야 합니다.")
            scenario.max_steps = args.max_steps
        trace = simulate(args.root, scenario)
    except (ScenarioError, FileNotFoundError) as err:
        print(f"실행하지 못했습니다: {err}", file=sys.stderr)
        return 2
    if args.format == "json":
        _print_json({"root": str(args.root.resolve()), **trace.to_dict()})
    else:
        print(trace.format())
    return 0 if trace.status == "completed" else 1


def _cmd_explore(args: argparse.Namespace) -> int:
    try:
        result = explore(args.root, limit=args.limit)
    except (ScenarioError, FileNotFoundError) as err:
        print(f"탐색하지 못했습니다: {err}", file=sys.stderr)
        return 2
    if args.format == "json":
        _print_json({"root": str(args.root.resolve()), **result.to_dict()})
    else:
        print(result.format())
    return 0 if result.ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sglab", description="Open Factory Spec v0.2.0 학습용 검증기")
    sub = parser.add_subparsers(dest="command", required=True)
    v = sub.add_parser("validate", help="팩토리 디렉터리를 검증한다")
    v.add_argument("root", type=Path, help="factory.yaml 이 있는 디렉터리")
    v.add_argument("--format", choices=["text", "json"], default="text")
    v.add_argument("--strict", action="store_true", help="경고도 실패로 취급")
    v.add_argument("-v", "--verbose", action="store_true", help="정보(info) 진단도 표시")
    v.set_defaults(func=_cmd_validate)
    s = sub.add_parser("simulate", help="시나리오대로 blueprint 를 따라가 본다(에이전트는 실행하지 않음)")
    s.add_argument("root", type=Path, help="factory.yaml 이 있는 디렉터리")
    s.add_argument("--scenario", type=Path, help="분기와 게이트 응답을 적은 YAML")
    s.add_argument("--policy", choices=POLICIES, help="시나리오에 없는 분기를 대신 고르는 정책(loop=순환 시험)")
    s.add_argument("--max-steps", type=int, help="전체 방문 상한(기본 50, 시나리오의 maxSteps 보다 우선)")
    s.add_argument("--format", choices=["text", "json"], default="text", help="출력 형식(json 은 기계가 읽는 출력)")
    s.set_defaults(func=_cmd_simulate)
    e = sub.add_parser("explore", help="blueprint 의 모든 경로·순환·막다른 stage 를 분석한다(시나리오 불필요)")
    e.add_argument("root", type=Path, help="factory.yaml 이 있는 디렉터리")
    e.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"나열할 완료 경로의 최대 개수(기본 {DEFAULT_LIMIT})")
    e.add_argument("--format", choices=["text", "json"], default="text", help="출력 형식(json 은 기계가 읽는 출력)")
    e.set_defaults(func=_cmd_explore)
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
