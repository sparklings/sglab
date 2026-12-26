"""명령줄: `sglab validate <팩토리 루트>`, `sglab simulate <팩토리 루트> --scenario <파일>`.

종료 코드(Warp 의 검증 스크립트와 같은 관례):
  0  오류 없음 (--strict 이면 경고도 없음) / simulate: end 에 도달
  1  검증 오류 발견 / simulate: end 에 도달하지 못함
  2  검증을 수행하지 못함(경로 오류 등) / simulate: 시나리오·팩토리 입력 오류
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from .agent import DEFAULT_TIMEOUT_S, AgentConfig
from .connectivity import check_connection, detect_agents
from .executor import AgentExecutor, check_workdir, load_replay
from .explore import DEFAULT_LIMIT, explore
from .deliverable import GitError, dirty_files, ensure_repo, head, snapshot
from .jobs import ControlConfig, JobManager
from .preview import PreviewManager
from . import projects
from .server import LOOPBACK, make_server, model_unset
from .release import ReleaseError, cancel_release
from .runs import RECORD_SCHEMA_VERSION, format_runs, list_runs, plan_prune, prune
from .runtime import DEFAULT_MAX_STEPS, POLICIES, Scenario, ScenarioError, load_blueprint, simulate
from .settings import Profile, SettingsError, describe, load as load_settings, remove as remove_profile, resolve, save as save_settings, upsert, use as use_profile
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


def _agent_command(backend: str = "claude") -> tuple[str, ...]:
    """에이전트 실행 명령. 테스트에서는 환경 변수 SGLAB_AGENT_COMMAND(JSON 목록)로 가짜 에이전트로 바꾼다."""
    raw = os.environ.get("SGLAB_AGENT_COMMAND")
    return tuple(str(x) for x in json.loads(raw)) if raw else (backend,)


def _select_profile(args: argparse.Namespace, meta: dict) -> tuple[Profile, object]:
    """이번 실행의 프로필: --profile > 이어하기 기록 > 설정의 활성 프로필. 키 환경 변수가 없으면 실행 전에 거부한다(D52)."""
    try:
        settings = load_settings()
        name = args.profile or meta.get("profile") or settings.active
        prof = settings.profiles.get(name)
        if prof is None and not args.profile and isinstance(meta.get("profileSnapshot"), dict):
            prof = Profile.from_dict(name, meta["profileSnapshot"])  # 설정에서 지워졌어도 처음 실행의 값으로 이어한다
        if prof is None:
            raise SettingsError(f"없는 프로필입니다: {name} (sglab settings list)")
        return prof, resolve(prof, os.environ)
    except SettingsError as err:
        raise ScenarioError(str(err)) from err


def _started_ts(meta: dict) -> float:
    """이어하기 때 처음 실행의 시작 시각(확인 시나리오가 이 시각 뒤에 쓴 스펙인지 가리는 기준, D71)."""
    try:
        return datetime.fromisoformat(str(meta["startedAt"])).timestamp()
    except (KeyError, ValueError):
        return datetime.now().timestamp()


def _confirm_run(args: argparse.Namespace, config: AgentConfig, resume_dir: Path | None = None, limits: dict | None = None,
                 profile: Profile | None = None) -> bool:
    limits = limits or {}
    cost = f"비용 상한 ${limits['max_cost']:g}" if limits.get("max_cost") else "비용 상한 없음"
    extra = f", 재시도 {limits['retries']}회" if limits.get("retries") else ""
    extra += f", verify 실패 {limits['max_verify_failures']}회까지" if limits.get("max_verify_failures") is not None else ""
    extra += f", 리뷰 수정 요청 {limits['max_review_rounds']}번까지" if limits.get("max_review_rounds") is not None else ""
    extra += f", 게이트 응답 {limits['gate_timeout']:g}초" if limits.get("gate_timeout") else ""
    resume = f"  이어하기:    {resume_dir.resolve()}  (기록된 결과는 다시 실행하지 않는다)\n" if resume_dir else ""
    print(
        "에이전트를 실행합니다(격리 없음, 사용자 계정 권한).\n"
        f"{resume}"
        f"  팩토리:      {args.root.resolve()}\n"
        + (f"  에이전트:    {describe(profile)}  (프로필 {profile.name})\n" if profile else "")
        + f"  작업 폴더:   {config.workdir}  (파일 도구는 이 폴더 밖을 읽거나 쓸 수 없다)\n"
        + ("" if config.model else "  모델:        미지정 — CLI 기본 모델로 돌아 가장 비싼 모델일 수 있다(같은 요청이 3~4배 비싼 일이 있었다). --model 로 고정을 권장한다\n")
        + f"  권한 모드:   {config.permission_mode}  (도구는 worker 역할별로 제한, Bash 는 implement 의 pytest·uv sync 와 review 의 pytest 만)\n"
        f"  제한:        stage 당 {config.timeout_s}초, 전체 방문 {args.max_steps}회, {cost}{extra}\n"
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


def _factory_fingerprint(root: Path) -> str:
    """팩토리 정의 파일 전체의 지문. 이어하기 때 정의가 바뀌었는지 알아채는 데 쓴다(줄바꿈 차이는 무시)."""
    h = hashlib.sha256()
    for path in sorted(p for p in Path(root).rglob("*") if p.is_file()):
        h.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        h.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()[:16]


def _find_resume_dir(target: str, log_dir: Path) -> Path:
    """`--resume` 의 대상 기록 폴더. `latest` 는 기록 폴더(--log-dir) 안에서 meta.json 이 있는 가장 최근 폴더."""
    if target == "latest":
        found = sorted(p for p in log_dir.iterdir() if (p / "meta.json").is_file()) if log_dir.is_dir() else []
        if not found:
            raise ScenarioError(f"이어할 실행 기록이 없습니다({log_dir.resolve()}). meta.json 이 없는 이전 버전의 기록은 이어할 수 없습니다.")
        return found[-1]
    path = Path(target)
    if not (path / "meta.json").is_file():
        raise ScenarioError(f"이어할 수 없습니다: {path.resolve()} 에 meta.json 이 없습니다(기록 폴더가 아니거나 이전 버전의 기록).")
    return path


def _cmd_run(args: argparse.Namespace) -> int:
    resume_dir: Path | None = None
    try:
        meta: dict = {}
        if args.resume:
            if args.request is not None or args.request_file is not None:
                raise ScenarioError("--resume 과 --request/--request-file 은 함께 쓸 수 없습니다. 요청은 기록(meta.json)에서 읽습니다.")
            resume_dir = _find_resume_dir(args.resume, args.log_dir)
            meta = json.loads((resume_dir / "meta.json").read_text(encoding="utf-8"))
            done = resume_dir / "run.json"
            if done.is_file() and json.loads(done.read_text(encoding="utf-8")).get("status") == "completed":
                raise ScenarioError(f"이미 완료된 실행입니다: {resume_dir.resolve()}")
            if Path(meta["root"]).resolve() != args.root.resolve():
                raise ScenarioError(f"기록은 다른 팩토리({meta['root']})의 것입니다. 같은 팩토리 루트를 지정하세요.")
            request = meta["request"]
        elif args.request is None and args.request_file is None:
            raise ScenarioError("--request, --request-file, --resume 중 하나가 필요합니다.")
        else:
            request = args.request if args.request is not None else args.request_file.read_text(encoding="utf-8")
        if not request.strip():
            raise ScenarioError("요청이 비어 있습니다.")
        # 이어하기에서 생략한 설정은 처음 실행의 값을 쓴다. --max-steps 만은 기본값을 쓴다(상한에 걸려 멈췄을 수 있으므로).
        stage_timeout = args.stage_timeout if args.stage_timeout is not None else meta.get("stageTimeout", DEFAULT_TIMEOUT_S)
        permission_mode = args.permission_mode or meta.get("permissionMode") or "acceptEdits"
        profile, resolved = _select_profile(args, meta)
        model = args.model or meta.get("model") or resolved.model
        workdir_arg = args.workdir if args.workdir is not None else Path(meta.get("workdir", "workspace"))
        if args.max_steps < 1 or stage_timeout < 1:
            raise ScenarioError("--max-steps 와 --stage-timeout 은 1 이상의 정수여야 합니다.")
        max_cost = args.max_cost if args.max_cost is not None else meta.get("maxCost")
        retries = args.retries if args.retries is not None else meta.get("retries", 0)
        max_vf = args.max_verify_failures if args.max_verify_failures is not None else meta.get("maxVerifyFailures", 3)
        max_rr = args.max_review_rounds if args.max_review_rounds is not None else meta.get("maxReviewRounds", 4)
        gate_timeout = args.gate_timeout if args.gate_timeout is not None else meta.get("gateTimeout")
        if (max_cost is not None and max_cost <= 0) or retries < 0 or max_vf < 1 or max_rr < 1 or (gate_timeout is not None and gate_timeout <= 0):
            raise ScenarioError("--max-cost·--gate-timeout 은 0 보다 크고, --retries 는 0 이상, --max-verify-failures·--max-review-rounds 는 1 이상이어야 합니다.")
        limits = {"max_cost": max_cost, "retries": retries, "max_verify_failures": max_vf, "max_review_rounds": max_rr, "gate_timeout": gate_timeout}
        gate_answers = _parse_gate_answers(args.gate_answer)
        workdir = check_workdir(workdir_arg, args.root)
        load_blueprint(args.root)  # 검증 오류가 있는 팩토리는 확인을 묻기 전에 거부한다
        fingerprint = _factory_fingerprint(args.root)
        if meta.get("factoryHash") and meta["factoryHash"] != fingerprint:
            print("경고: 팩토리 정의가 중단 이후 바뀌었습니다. 기록된 stage 결과는 이전 정의로 만든 것이며, "
                  "경로가 어긋나면 resume-mismatch 로 멈춥니다.", file=sys.stderr)
        config = AgentConfig(
            workdir=workdir, command=_agent_command(resolved.backend), permission_mode=permission_mode, timeout_s=stage_timeout, model=model,
            backend=resolved.backend, env=resolved.env, cost_mode=resolved.cost_mode, profile=resolved.profile, base_url=resolved.base_url,
        )
        if not _confirm_run(args, config, resume_dir, limits, profile):
            print("취소했습니다.", file=sys.stderr)
            return 2
        git_ok = True
        try:  # 산출물은 git 저장소로 다룬다(D36). git 이 없어도 실행은 계속한다.
            ensure_repo(workdir)
            base_commit = meta["baseCommit"] if resume_dir is not None and "baseCommit" in meta else head(workdir)
        except GitError as err:
            git_ok, base_commit = False, None
            print(f"경고: 산출물을 git 으로 기록하지 못합니다({err}). 실행은 계속합니다.", file=sys.stderr)
        if git_ok and resume_dir is None:  # 이전 실행이 남긴 커밋되지 않은 변경은 이번 실행의 에이전트가 기존 파일로 읽는다(D69)
            try:
                left = dirty_files(workdir)
            except GitError:
                left = []
            if left:
                shown = ", ".join(left[:5]) + (f" 외 {len(left) - 5}개" if len(left) > 5 else "")
                print(f"경고: 작업 폴더에 커밋되지 않은 변경 {len(left)}개가 있습니다(이전 실행의 흔적일 수 있음): {shown}", file=sys.stderr)
        if resume_dir is not None:
            log_dir, replay = resume_dir, load_replay(resume_dir)
        else:
            run_id = args.run_id if args.run_id is not None else datetime.now().strftime("%Y%m%d-%H%M%S")
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]*", run_id):
                raise ScenarioError("--run-id 는 영문·숫자·._- 만 쓸 수 있고 . 로 시작할 수 없습니다.")
            log_dir, replay = args.log_dir / run_id, None
            if (log_dir / "meta.json").exists():
                raise ScenarioError(f"이미 기록이 있는 실행 이름입니다: {log_dir}. 이어하려면 --resume 을 쓰세요.")
            log_dir.mkdir(parents=True, exist_ok=True)
            (log_dir / "meta.json").write_text(json.dumps({
                "schemaVersion": RECORD_SCHEMA_VERSION, "root": str(args.root.resolve()), "request": request.strip(), "workdir": str(workdir),
                "permissionMode": permission_mode, "model": model, "stageTimeout": stage_timeout,
                "startedAt": datetime.now().isoformat(timespec="seconds"), "factoryHash": fingerprint, "baseCommit": base_commit,
                "maxCost": max_cost, "retries": retries, "maxVerifyFailures": max_vf, "maxReviewRounds": max_rr, "gateTimeout": gate_timeout,
                "profile": profile.name, "profileSnapshot": profile.to_dict(),  # 키 값은 없다(환경 변수 이름만)
            }, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        executor = AgentExecutor.from_factory(
            args.root, config=config, request=request, log_dir=log_dir, gate_answers=gate_answers, replay=replay,
            max_cost=max_cost, retries=retries, max_verify_failures=max_vf, max_review_rounds=max_rr, gate_timeout=gate_timeout,
            checks_since=_started_ts(meta) if resume_dir is not None else datetime.now().timestamp(),
        )
        trace = simulate(args.root, Scenario(max_steps=args.max_steps), executor)
    except (ScenarioError, FileNotFoundError, OSError) as err:
        print(f"실행하지 못했습니다: {err}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        # 호출·게이트 응답은 끝날 때마다 기록되므로 지금까지의 결과는 남아 있다.
        print(f"\n중단했습니다. 이어하려면: sglab run {args.root} --resume {log_dir}", file=sys.stderr)
        return 130
    payload = {"root": str(args.root.resolve()), "logDir": str(log_dir.resolve()), "request": request.strip(), **trace.to_dict()}
    if trace.status == "completed" and git_ok:
        try:
            payload["deliverable"] = {**snapshot(workdir, log_dir.name, request), "base": base_commit}
        except GitError as err:
            print(f"경고: 산출물 커밋·태그에 실패했습니다({err}).", file=sys.stderr)
    if trace.status == "gate-pending" and executor.pending_gate:
        payload["pendingGate"] = executor.pending_gate
    if gate_answers:
        payload["gateAnswers"] = gate_answers  # 사람이 아니라 미리 지정한 응답이 있었음을 결과에 남긴다
    for name, left in executor.unused_gate_answers().items():
        print(f"경고: 게이트 '{name}' 의 미리 지정한 응답 {len(left)}개를 쓰지 않았습니다(이름 오타?).", file=sys.stderr)
    payload["schemaVersion"] = RECORD_SCHEMA_VERSION
    (log_dir / "run.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    if args.format == "json":
        _print_json(payload)
    else:
        print(trace.format())
        print(f"기록: {log_dir.resolve()}")
        if "deliverable" in payload and payload["deliverable"]["tag"]:
            print(f"산출물: 커밋 {payload['deliverable']['commit'][:8]}, 태그 {payload['deliverable']['tag']}")
        if trace.status != "completed":
            print(f"이어하려면: sglab run {args.root} --resume {log_dir}", file=sys.stderr)
    return 0 if trace.status == "completed" else 1


def _cmd_runs_prune(args: argparse.Namespace) -> int:
    if args.keep is None:
        print("--prune 에는 --keep N(남길 최근 실행 수)이 필요합니다.", file=sys.stderr)
        return 2
    try:
        targets = plan_prune(args.log_dir, args.keep, args.include_incomplete)
    except ValueError as err:
        print(str(err), file=sys.stderr)
        return 2
    if not targets:
        print("지울 기록이 없습니다.")
        return 0
    print(f"지울 기록 {len(targets)}개(최근 {args.keep}개와, --include-incomplete 가 없으면 이어할 수 있는 기록은 남김):")
    for r in targets:
        print(f"  {r.id}  {r.status}  ${r.cost:.4f}")
    if not args.yes:
        print("지우려면 --yes 를 붙여 다시 실행하세요(되돌릴 수 없습니다).")
        return 0
    print(f"{prune(args.log_dir, targets)}개를 지웠습니다.")
    return 0


def _cmd_settings(args: argparse.Namespace) -> int:
    """에이전트 프로필 설정(D52). 키 값은 받지도 쓰지도 않는다. 환경 변수 이름만 다룬다."""
    try:
        settings = load_settings()
        act = args.action
        if act == "list":
            rows = [{"name": n, "active": n == settings.active, **p.to_dict()} for n, p in settings.profiles.items()]
            if args.format == "json":
                _print_json(rows)
            else:
                for r in rows:
                    print(f"{'*' if r['active'] else ' '} {r['name']}: {describe(settings.profiles[r['name']])}")
            return 0
        if act == "detect":
            found = detect_agents()
            if args.format == "json":
                _print_json(found)
            else:
                for a in found:
                    state = f"설치됨 {a['version'] or ''}".strip() if a["installed"] else "없음"
                    print(f"{a['name']:10} {state}  {'(sglab 지원)' if a['supported'] else '(아직 sglab 이 실행하지 못함)'}")
            return 0
        if act == "test":
            name = args.name or settings.active
            if name not in settings.profiles:
                raise SettingsError(f"없는 프로필입니다: {name}")
            result = check_connection(settings.profiles[name], os.environ)
            if args.format == "json":
                _print_json(result)
            else:
                print(("OK  " if result["ok"] else "실패  ") + result["message"])
                if result.get("usage"):
                    u = result["usage"]
                    print(f"이번 달 사용량: 요청 {u['requests']}건, 토큰 {u['tokens']}  ({u['note']})")
            return 0 if result["ok"] else 1
        if not args.name:
            raise SettingsError(f"'{act}' 에는 프로필 이름이 필요합니다.")
        if act == "use":
            use_profile(settings, args.name)
        elif act == "remove":
            remove_profile(settings, args.name)
        else:  # set: 지정한 값으로 프로필을 통째로 만든다(없는 항목은 기본값)
            upsert(settings, Profile(name=args.name, backend=args.backend, model=args.model, base_url=args.base_url,
                                     api_key_env=args.api_key_env, cost_mode=args.cost_mode))
        save_settings(settings)
        print(f"저장했습니다: {args.name} ({act})")
        return 0
    except SettingsError as err:
        print(f"설정 오류: {err}", file=sys.stderr)
        return 2


def _cmd_release_cancel(args: argparse.Namespace) -> int:
    """최신 릴리즈를 취소한다(D60). 확인 질문을 거친다(--yes 로 건너뜀)."""
    from .release import latest_version
    from .deliverable import tags
    wd = args.workdir
    try:
        target = args.version or latest_version(tags(wd, "v")) if (wd / ".git").exists() else None
        if not args.yes:
            answer = input(f"{wd} 의 릴리즈 {target or '(없음)'} 을 취소합니다(릴리즈 커밋을 되돌리고 태그를 canceled/ 로 옮김). 계속할까요? [y/N] ")
            if answer.strip().lower() not in ("y", "yes"):
                print("취소하지 않았습니다.", file=sys.stderr)
                return 1
        out = cancel_release(wd, args.version)
    except (ReleaseError, GitError) as err:
        print(f"릴리즈를 취소하지 못했습니다: {err}", file=sys.stderr)
        return 1
    print(f"릴리즈 {out['version']} 을 취소했습니다. 태그는 {out['tag']} 로 옮겼고 되돌림 커밋은 {str(out['revert'])[:8]} 입니다. "
          "아카이브 zip 은 지우지 않았습니다.")
    return 0


def _cmd_runs(args: argparse.Namespace) -> int:
    if args.prune:
        return _cmd_runs_prune(args)
    runs = list_runs(args.log_dir, args.limit)
    if args.format == "json":
        print(json.dumps([r.to_dict() for r in runs], ensure_ascii=False, indent=2))
    elif runs:
        print(format_runs(runs))
    else:
        print(f"실행 기록이 없습니다({args.log_dir.resolve()}).")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    if args.host not in LOOPBACK:
        print(f"루프백 주소({', '.join(LOOPBACK)})에만 열 수 있습니다(인증이 없는 읽기 API 입니다): {args.host}", file=sys.stderr)
        return 2
    jobs = None
    if args.control:
        try:
            load_blueprint(args.factory)  # 검증 오류가 있는 팩토리로는 실행을 열지 않는다
            workdir = check_workdir(args.workdir, args.factory)
            if args.max_steps < 1 or (args.stage_timeout is not None and args.stage_timeout < 1):
                raise ScenarioError("--max-steps 와 --stage-timeout 은 1 이상의 정수여야 합니다.")
        except (ScenarioError, FileNotFoundError, OSError) as err:
            print(f"실행 제어를 켤 수 없습니다: {err}", file=sys.stderr)
            return 2
        if (args.max_cost is not None and args.max_cost <= 0) or args.retries < 0 or (args.max_verify_failures is not None and args.max_verify_failures < 1) \
                or (args.max_review_rounds is not None and args.max_review_rounds < 1):
            print("실행 제어를 켤 수 없습니다: --max-cost 는 0 보다 크고 --retries 는 0 이상, --max-verify-failures·--max-review-rounds 는 1 이상이어야 합니다.", file=sys.stderr)
            return 2
        root = None
        if projects.is_deliverable(workdir):  # 작업 폴더 자체가 결과물이면 옛 방식(결과물 하나) 그대로
            print(f"안내: {workdir} 자체가 결과물이라 결과물 하나만 씁니다. 결과물을 여러 개 쓰려면 workspace/<이름>/ 으로 옮기고 다시 시작하세요.", file=sys.stderr)
        else:
            workdir.mkdir(parents=True, exist_ok=True)
            root = workdir
        jobs = JobManager(ControlConfig(factory=args.factory.resolve(), workdir=workdir, root=root, log_dir=args.log_dir.resolve(), model=args.model,
                                        stage_timeout=args.stage_timeout, max_steps=args.max_steps, max_cost=args.max_cost, retries=args.retries,
                                        max_verify_failures=args.max_verify_failures, max_review_rounds=args.max_review_rounds))
    if not 1 <= args.preview_port <= 65535 or args.preview_port == args.port:
        print("--preview-port 는 1~65535 이고 --port 와 달라야 합니다.", file=sys.stderr)
        return 2
    if jobs is not None and model_unset(jobs):
        print("경고: 모델이 지정되지 않았습니다. 웹에서 시작하는 실행은 CLI 기본 모델로 돌아 비용이 크게 달라질 수 있습니다(--model 또는 설정의 활성 프로필로 고정).", file=sys.stderr)
    preview_dir = jobs.config.workdir if jobs else args.workdir
    args.log_dir.mkdir(parents=True, exist_ok=True)
    preview = PreviewManager(preview_dir, args.preview_port, log_path=args.log_dir / "preview.log")
    try:
        server = make_server(args.log_dir, args.host, args.port, jobs=jobs, preview=preview)
    except OSError as err:
        print(f"서버를 열지 못했습니다: {err}", file=sys.stderr)
        return 2
    url = f"http://{args.host}:{server.server_address[1]}/"
    if jobs:
        print(f"대시보드·웹 UI(실행 제어 켜짐): {url}\n  에이전트가 사용자 계정 권한으로 '{jobs.config.workdir}' 에서 실행됩니다(격리 없음, 비용 발생). 한 번에 하나만 실행하고 나머지는 대기열에서 기다립니다.")
        print(f"  결과물 미리보기: 대시보드의 버튼으로 시작하면 http://127.0.0.1:{args.preview_port}/ 에 열립니다(sglab 이 띄운 서버만 끝냅니다).")
    else:
        print(f"대시보드·읽기 전용 API: {url}  (기록 {args.log_dir.resolve()})")
    print("끝내려면 Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n끝냈습니다.")
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sglab", description="Open Factory Spec v0.2.0 기반 소프트웨어 팩토리")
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
    src = r.add_mutually_exclusive_group()
    src.add_argument("--request", help="처리할 요청 문장")
    src.add_argument("--request-file", type=Path, help="요청이 적힌 텍스트 파일(UTF-8)")
    r.add_argument("--workdir", type=Path, help="에이전트의 작업 폴더(기본 workspace, 이어하기는 처음 값). 팩토리 정의와 겹치면 거부")
    r.add_argument("--stage-timeout", type=int, help=f"stage 한 번의 제한 시간(초, 기본 {DEFAULT_TIMEOUT_S}, 이어하기는 처음 값)")
    r.add_argument("--permission-mode", choices=["acceptEdits", "plan"], help="기본 acceptEdits(이어하기는 처음 값). plan 은 읽기 전용으로만 돌려 본다")
    r.add_argument("--model", help="에이전트 모델(기본은 CLI 기본값, 이어하기는 처음 값)")
    r.add_argument("--profile", help="에이전트 프로필(sglab settings list, 기본은 활성 프로필, 이어하기는 처음 값)")
    r.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS, help=f"전체 방문 상한(기본 {DEFAULT_MAX_STEPS})")
    r.add_argument("--log-dir", type=Path, default=Path(".sglab-run"), help="실행 기록 폴더(기본 .sglab-run, git 제외)")
    r.add_argument("--format", choices=["text", "json"], default="text", help="출력 형식")
    r.add_argument("--gate-answer", action="append", default=[], metavar="게이트=응답",
                   help="게이트 응답을 미리 지정한다(반복 가능, 같은 게이트는 방문 순서대로 소비, 없으면 사람에게 묻는다)")
    r.add_argument("--resume", metavar="기록폴더|latest",
                   help="중단된 실행을 이어한다. 기록된 결과는 다시 실행하지 않는다(요청·작업 폴더·모델은 처음 값, --max-steps 는 새로 지정)")
    r.add_argument("--max-cost", type=float, metavar="USD", help="누적 비용 상한(달러, 기본 없음). 닿으면 다음 호출 전에 멈춘다(cost-limit). 이어하기에서 올릴 수 있다")
    r.add_argument("--retries", type=int, metavar="N", help="일시적인 호출 실패(agent-error, agent-timeout)를 다시 시도하는 횟수(기본 0)")
    r.add_argument("--max-review-rounds", type=int, metavar="N", help="리뷰가 수정 요청을 N 번 하면 멈춘다(review-limit, 기본 4). 풀 수 없는 요청이 비용 상한까지 도는 것을 막는다")
    r.add_argument("--max-verify-failures", type=int, metavar="N", help="verify 가 N 번 실패하면 멈춘다(verify-failed, 기본 3)")
    r.add_argument("--gate-timeout", type=float, metavar="초", help="터미널 게이트 응답을 기다리는 시간(기본 무제한). 지나면 gate-pending 으로 멈춘다")
    r.add_argument("--run-id", metavar="이름", help="기록 폴더 이름을 정한다(영문·숫자·._-, 이미 기록이 있으면 거부). 웹 UI 가 실행을 시작할 때 쓴다")
    r.add_argument("--yes", action="store_true", help="실행 전 확인 질문을 건너뛴다")
    r.set_defaults(func=_cmd_run)
    u = sub.add_parser("runs", help="실행 기록(.sglab-run)을 요약해 보여 준다(경로·비용·루프·검토 결과·상태)")
    u.add_argument("--log-dir", type=Path, default=Path(".sglab-run"), help="실행 기록 폴더(기본 .sglab-run)")
    u.add_argument("--limit", type=int, default=20, help="보여 줄 최근 실행 수(기본 20)")
    u.add_argument("--format", choices=["text", "json"], default="text", help="출력 형식")
    u.add_argument("--prune", action="store_true", help="오래된 기록을 지운다(--keep 필요, --yes 가 없으면 목록만 보임)")
    u.add_argument("--keep", type=int, help="--prune 때 남길 최근 실행 수(1 이상)")
    u.add_argument("--include-incomplete", action="store_true", help="--prune 때 끝나지 않은(이어할 수 있는) 기록도 지운다")
    u.add_argument("--yes", action="store_true", help="--prune 을 실제로 실행한다")
    u.set_defaults(func=_cmd_runs)
    rc = sub.add_parser("release-cancel", help="결과물의 최신 릴리즈를 취소한다(릴리즈 커밋을 되돌리고 태그를 canceled/ 로 옮긴다)")
    rc.add_argument("--workdir", type=Path, default=Path("workspace"), help="결과물 폴더(기본 workspace)")
    rc.add_argument("--version", help="취소할 버전(최신 릴리즈만 가능, 생략하면 최신)")
    rc.add_argument("--yes", action="store_true", help="확인 질문을 건너뛴다")
    rc.set_defaults(func=_cmd_release_cancel)
    st = sub.add_parser("settings", help="에이전트 프로필 설정(백엔드·모델·호환 서버 주소·키 환경 변수 이름). 키 값은 저장하지 않는다")
    st.add_argument("action", choices=["list", "detect", "test", "use", "set", "remove"], nargs="?", default="list")
    st.add_argument("name", nargs="?", help="프로필 이름(use·set·remove 필수, test 는 생략하면 활성 프로필)")
    st.add_argument("--backend", default="claude", help="set: 백엔드(기본 claude)")
    st.add_argument("--model", help="set: 모델 이름")
    st.add_argument("--base-url", help="set: 호환 서버 주소(예: http://127.0.0.1:31415/v1)")
    st.add_argument("--api-key-env", help="set: 키를 담은 **환경 변수 이름**(예: FREELLMAPI_KEY). 키 값이 아니다")
    st.add_argument("--cost-mode", default="reported", choices=["reported", "free"], help="set: free 면 금액을 0 으로 기록(정가 환산은 참고용으로만 남김)")
    st.add_argument("--format", choices=["text", "json"], default="text")
    st.set_defaults(func=_cmd_settings)
    sv = sub.add_parser("serve", help="실행 기록을 읽는 로컬 전용 읽기 API 를 연다(GET 만, 127.0.0.1)")
    sv.add_argument("--log-dir", type=Path, default=Path(".sglab-run"), help="실행 기록 폴더(기본 .sglab-run)")
    sv.add_argument("--host", default="127.0.0.1", help="묶을 주소(루프백만 허용, 기본 127.0.0.1)")
    sv.add_argument("--port", type=int, default=3944, help="대시보드 포트(기본 3944)")
    sv.add_argument("--preview-port", type=int, default=4000, help="결과물 미리보기 포트(기본 4000, 127.0.0.1 에만 열림)")
    sv.add_argument("--control", action="store_true", help="웹에서 실행 시작·게이트 응답·이어하기를 허용한다(기본은 읽기 전용). 비용이 들고 격리가 없다")
    sv.add_argument("--factory", type=Path, default=Path("factory"), help="--control 때 실행할 팩토리 루트(기본 factory)")
    sv.add_argument("--workdir", type=Path, default=Path("workspace"), help="--control 때 에이전트의 작업 폴더(기본 workspace). 웹에서는 바꿀 수 없다")
    sv.add_argument("--model", help="--control 때 에이전트 모델(기본은 CLI 기본값)")
    sv.add_argument("--stage-timeout", type=int, help=f"--control 때 stage 한 번의 제한 시간(초, 기본 {DEFAULT_TIMEOUT_S})")
    sv.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS, help=f"--control 때 전체 방문 상한(기본 {DEFAULT_MAX_STEPS})")
    sv.add_argument("--max-cost", type=float, metavar="USD", help="--control 때 실행마다 거는 누적 비용 상한(달러, 기본 없음)")
    sv.add_argument("--retries", type=int, default=0, metavar="N", help="--control 때 일시적 호출 실패를 다시 시도하는 횟수(기본 0)")
    sv.add_argument("--max-review-rounds", type=int, metavar="N", help="--control 때 리뷰 수정 요청 상한(기본 run 의 기본값 4)")
    sv.add_argument("--max-verify-failures", type=int, metavar="N", help="--control 때 verify 실패 상한(기본 run 의 기본값 3)")
    sv.set_defaults(func=_cmd_serve)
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
