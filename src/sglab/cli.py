"""명령줄: `sglab validate <팩토리 루트>`, `sglab simulate <팩토리 루트> --scenario <파일>`.

종료 코드(Warp 의 검증 스크립트와 같은 관례):
  0  오류 없음 (--strict 이면 경고도 없음) / simulate: end 에 도달
  1  검증 오류 발견 / simulate: end 에 도달하지 못함
  2  검증을 수행하지 못함(경로 오류 등) / simulate: 시나리오·팩토리 입력 오류
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from .agent import DEFAULT_TIMEOUT_S, AgentConfig
from .executor import AgentExecutor, check_workdir
from .explore import DEFAULT_LIMIT, explore
from .runtime import DEFAULT_MAX_STEPS, POLICIES, Scenario, ScenarioError, load_blueprint, simulate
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


def _agent_command() -> tuple[str, ...]:
    """에이전트 실행 명령. 테스트에서는 환경 변수 SGLAB_AGENT_COMMAND(JSON 목록)로 가짜 에이전트로 바꾼다."""
    raw = os.environ.get("SGLAB_AGENT_COMMAND")
    return tuple(str(x) for x in json.loads(raw)) if raw else ("claude",)


def _confirm_run(args: argparse.Namespace, config: AgentConfig) -> bool:
    print(
        "에이전트를 실행합니다(격리 없음, 사용자 계정 권한).\n"
        f"  팩토리:      {args.root.resolve()}\n"
        f"  작업 폴더:   {config.workdir}  (파일 도구는 이 폴더 밖을 읽거나 쓸 수 없다)\n"
        f"  권한 모드:   {config.permission_mode}  (도구는 worker 역할별로 제한, Bash 는 implement 의 pytest·uv sync 만)\n"
        f"  제한:        stage 당 {config.timeout_s}초, 전체 방문 {args.max_steps}회, 비용 상한 없음\n"
        f"  기록:        {args.log_dir.resolve()}",
        file=sys.stderr,
    )
    if args.yes:
        return True
    if not sys.stdin.isatty():
        print("비대화형 입력이라 확인할 수 없습니다. 실행하려면 --yes 를 주세요.", file=sys.stderr)
        return False
    return input("계속할까요? [y/N] ").strip().lower() in ("y", "yes")


def _parse_gate_answers(items: list[str]) -> dict[str, list[str]]:
    """`--gate-answer 이름=응답` 목록을 게이트 이름별 응답 목록으로 만든다(같은 이름은 순서대로 소비)."""
    answers: dict[str, list[str]] = {}
    for item in items:
        name, sep, value = item.partition("=")  # 첫 '=' 에서만 나눈다(응답에 '=' 가 들어갈 수 있다)
        if not sep or not name.strip() or not value.strip():
            raise ScenarioError(f"--gate-answer 는 '게이트이름=응답' 형식이어야 합니다: {item!r}")
        answers.setdefault(name.strip(), []).append(value.strip())
    return answers


def _cmd_run(args: argparse.Namespace) -> int:
    try:
        request = args.request if args.request is not None else args.request_file.read_text(encoding="utf-8")
        if not request.strip():
            raise ScenarioError("요청이 비어 있습니다.")
        if args.max_steps < 1 or args.stage_timeout < 1:
            raise ScenarioError("--max-steps 와 --stage-timeout 은 1 이상의 정수여야 합니다.")
        gate_answers = _parse_gate_answers(args.gate_answer)
        workdir = check_workdir(args.workdir, args.root)
        load_blueprint(args.root)  # 검증 오류가 있는 팩토리는 확인을 묻기 전에 거부한다
        config = AgentConfig(
            workdir=workdir, command=_agent_command(), permission_mode=args.permission_mode,
            timeout_s=args.stage_timeout, model=args.model,
        )
        if not _confirm_run(args, config):
            print("취소했습니다.", file=sys.stderr)
            return 2
        log_dir = args.log_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
        executor = AgentExecutor.from_factory(args.root, config=config, request=request, log_dir=log_dir, gate_answers=gate_answers)
        trace = simulate(args.root, Scenario(max_steps=args.max_steps), executor)
    except (ScenarioError, FileNotFoundError, OSError) as err:
        print(f"실행하지 못했습니다: {err}", file=sys.stderr)
        return 2
    payload = {"root": str(args.root.resolve()), "logDir": str(log_dir.resolve()), "request": request.strip(), **trace.to_dict()}
    if gate_answers:
        payload["gateAnswers"] = gate_answers  # 사람이 아니라 미리 지정한 응답이 있었음을 결과에 남긴다
    for name, left in executor.unused_gate_answers().items():
        print(f"경고: 게이트 '{name}' 의 미리 지정한 응답 {len(left)}개를 쓰지 않았습니다(이름 오타?).", file=sys.stderr)
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "run.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    if args.format == "json":
        _print_json(payload)
    else:
        print(trace.format())
        print(f"기록: {log_dir.resolve()}")
    return 0 if trace.status == "completed" else 1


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
    r = sub.add_parser("run", help="blueprint 를 따라가며 각 stage 를 실제 에이전트(Claude Code CLI)로 실행한다")
    r.add_argument("root", type=Path, help="factory.yaml 이 있는 디렉터리")
    src = r.add_mutually_exclusive_group(required=True)
    src.add_argument("--request", help="처리할 요청 문장")
    src.add_argument("--request-file", type=Path, help="요청이 적힌 텍스트 파일(UTF-8)")
    r.add_argument("--workdir", type=Path, default=Path("workspace"), help="에이전트의 작업 폴더(기본 workspace). 팩토리 정의와 겹치면 거부")
    r.add_argument("--stage-timeout", type=int, default=DEFAULT_TIMEOUT_S, help=f"stage 한 번의 제한 시간(초, 기본 {DEFAULT_TIMEOUT_S})")
    r.add_argument("--permission-mode", choices=["acceptEdits", "plan"], default="acceptEdits", help="plan 은 읽기 전용으로만 돌려 본다")
    r.add_argument("--model", help="에이전트 모델(기본은 CLI 기본값)")
    r.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS, help=f"전체 방문 상한(기본 {DEFAULT_MAX_STEPS})")
    r.add_argument("--log-dir", type=Path, default=Path(".sglab-run"), help="실행 기록 폴더(기본 .sglab-run, git 제외)")
    r.add_argument("--format", choices=["text", "json"], default="text", help="출력 형식")
    r.add_argument("--gate-answer", action="append", default=[], metavar="게이트=응답",
                   help="게이트 응답을 미리 지정한다(반복 가능, 같은 게이트는 방문 순서대로 소비, 없으면 사람에게 묻는다)")
    r.add_argument("--yes", action="store_true", help="실행 전 확인 질문을 건너뛴다")
    r.set_defaults(func=_cmd_run)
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
