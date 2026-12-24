"""SPEC §5 크로스파일 불변식. JSON Schema 가 표현할 수 없는 규칙들이다.

스키마가 이미 강제하는 규칙(예: 스테이지 자동화의 per-run override 금지, 스코어러 대상 1개,
signature 웹훅의 signatureScheme)은 여기서 다시 검사하지 않는다. 중복 보고를 피하기 위해서다.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from .blueprint import BlueprintInfo, analyze_blueprint
from .context import RESERVED_ALIASES, Ctx, as_dict, as_list
from .diagnostics import Diagnostic
from .loader import FactoryTree, Resource

_HEADER_TOKEN = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
# SPEC §5.6 은 "Authorization, Cookie 같은 자격 증명 헤더"라고만 한다. 전체 목록은 정의되어 있지 않다.
# 아래는 우리의 결정이다(docs/decisions.md D14).
_CREDENTIAL_HEADERS = {
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x-auth-token",
}


@dataclass(frozen=True)
class _Repo:
    owner: str
    name: str
    forge: str | None


# ---------------------------------------------------------------- §5.1 Factory
def _repos(ctx: Ctx) -> list[_Repo]:
    forges = [f for f in as_list(ctx.factory.get("codeForges")) if isinstance(f, str)]
    out = []
    for i, raw in enumerate(as_list(ctx.factory.get("repositories"))):
        repo = as_dict(raw)
        owner, name = repo.get("owner"), repo.get("name")
        if not isinstance(owner, str) or not isinstance(name, str):
            continue
        forge = repo.get("codeForge") if isinstance(repo.get("codeForge"), str) else None
        if forge is None and len(forges) == 1:
            forge = forges[0]  # 단일 forge 는 상속된다(SPEC §5.1)
        elif forge is None and len(forges) > 1:
            ctx.error(
                "inv.forge-ambiguous",
                f"codeForges 가 {len(forges)}개라서 repositories[{i}]({owner}/{name})에 codeForge 가 필요합니다.",
                ctx.factory_file,
                f"/repositories/{i}",
                "§5.1",
            )
        elif forge is not None and forges and forge not in forges:
            ctx.warning(
                "inv.forge-not-listed",
                f"repositories[{i}] 의 codeForge '{forge}' 가 codeForges 목록에 없습니다(스펙은 이 경우를 정하지 않음).",
                ctx.factory_file,
                f"/repositories/{i}/codeForge",
                "§5.1",
            )
        out.append(_Repo(owner, name, forge))
    return out


def _check_required_repos(ctx: Ctx, repos: list[_Repo], items: Any, file: str, pointer: str) -> None:
    """worker/automation 의 requiredRepos 는 factory.yaml 에 선언된 저장소여야 한다(SPEC §5.1)."""
    for i, raw in enumerate(as_list(items)):
        item = as_dict(raw)
        owner, name = item.get("owner"), item.get("name")
        forge = item.get("codeForge")
        if not isinstance(owner, str) or not isinstance(name, str):
            continue
        matches = [r for r in repos if r.owner == owner and r.name == name and (forge is None or r.forge == forge)]
        ptr = f"{pointer}/{i}"
        if not matches:
            self_forge = f" (codeForge: {forge})" if forge else ""
            ctx.error(
                "inv.required-repo-undeclared",
                f"requiredRepos 의 {owner}/{name}{self_forge} 이(가) factory.yaml 의 repositories 에 없습니다.",
                file,
                ptr,
                "§5.1",
            )
        elif forge is None and len({m.forge for m in matches}) > 1:
            ctx.error(
                "inv.required-repo-ambiguous",
                f"{owner}/{name} 이(가) 여러 forge 에 선언되어 있어 codeForge 를 지정해야 합니다.",
                file,
                ptr,
                "§5.1",
            )


def _check_factory(ctx: Ctx, repos: list[_Repo]) -> None:
    f = ctx.factory_file
    for key in ("workerDefaults", "agentDefaults"):
        ctx.check_runner(as_dict(ctx.factory.get(key)).get("runner"), f, f"/{key}/runner")
    ctx.check_runner(as_dict(ctx.factory.get("scorerDefaults")).get("runner"), f, "/scorerDefaults/runner")

    extends = ctx.factory.get("extends")
    for i, ref in enumerate([extends] if isinstance(extends, str) else as_list(extends)):
        ctx.check_ref("settings", ref, set(), f, f"/extends/{i}", "§4.1")


def _check_imports(ctx: Ctx) -> None:
    for res in ctx.tree.of_kind("import"):
        alias = res.name
        if alias in RESERVED_ALIASES:
            ctx.error("inv.import-alias-reserved", f"import alias '{alias}' 는 예약되어 있습니다(warp, team 금지).", res.path, spec="§4.1")
        if re.search(r"\s", alias):
            ctx.error("inv.import-alias-space", f"import alias '{alias}' 에 공백이 있습니다.", res.path, spec="§4.1")


# ---------------------------------------------------------------- §5.2 Workers
def _check_workers(ctx: Ctx, repos: list[_Repo]) -> None:
    workers = ctx.workers
    foremen = [n for n, r in workers.items() if r.data.get("workerRole") == "foreman"]
    has_blueprint = isinstance(ctx.factory.get("blueprint"), dict)

    if len(foremen) > 1:
        ctx.error(
            "inv.foreman-count",
            f"foreman 이 {len(foremen)}명입니다({', '.join(sorted(foremen))}). 정확히 1명이어야 합니다.",
            "workers",
            spec="§5.2",
        )
    elif not foremen:
        if ctx.shared_possible:
            ctx.warning(
                "inv.foreman-unverified",
                "로컬에 foreman 이 없습니다. 공유 컴포넌트가 공급할 수 있지만 이 검증기는 해석하지 않아 확인할 수 없습니다.",
                "workers",
                spec="§5.2",
            )
        else:
            ctx.error(
                "inv.foreman-count",
                "foreman 이 없습니다. 공유 컴포넌트가 없다면 로컬 워커 하나가 workerRole: foreman 이어야 합니다.",
                "workers",
                spec="§5.2",
            )
    if not workers and not ctx.shared_possible:
        ctx.error("inv.no-workers", "유효한 워커가 하나도 없습니다(최소 1개 필요).", "workers", spec="§5.2")

    for name, res in workers.items():
        data = res.data
        ctx.check_runner(data.get("runner"), res.path, "/runner")
        if "extends" in data:
            ctx.check_ref("worker", data["extends"], set(), res.path, "/extends", "§5.2")
        _check_required_repos(ctx, repos, data.get("requiredRepos"), res.path, "/requiredRepos")

        if "spawnableBy" in data:
            if has_blueprint:
                ctx.error(
                    "inv.spawnable-with-blueprint",
                    "factory.yaml 에 blueprint 가 있으면 spawnableBy 를 선언할 수 없습니다(그래프가 관계를 결정).",
                    res.path,
                    "/spawnableBy",
                    "§5.2",
                )
            for i, target in enumerate(as_list(data["spawnableBy"])):
                if isinstance(target, str) and target not in ctx.local_worker_names:
                    ctx.error(
                        "inv.spawnable-unknown",
                        f"spawnableBy 의 '{target}' 이(가) workers/ 에 없습니다.",
                        res.path,
                        f"/spawnableBy/{i}",
                        "§5.2",
                    )


# ------------------------------------------------------------ §5.4 Automations
def _check_stage_ref(ctx: Ctx, bp: BlueprintInfo, stage: Any, file: str, pointer: str, spec: str) -> None:
    if not isinstance(stage, str):
        return
    if not bp.present:
        ctx.error("inv.stage-requires-blueprint", f"stage '{stage}' 을(를) 지정하려면 factory.yaml 에 blueprint 가 있어야 합니다.", file, pointer, spec)
    elif stage in bp.stage_names:
        return
    elif not bp.complete:
        ctx.warning("inv.stage-unverified", f"stage '{stage}' 이(가) 공유 blueprint 에 있는지 확인할 수 없습니다.", file, pointer, spec)
    else:
        ctx.error("inv.stage-unknown", f"blueprint 에 stage '{stage}' 이(가) 없습니다.", file, pointer, spec)


def _check_automations(ctx: Ctx, repos: list[_Repo], bp: BlueprintInfo) -> None:
    for res in ctx.tree.of_kind("automation"):
        data = res.data
        ctx.check_runner(data.get("runner"), res.path, "/runner")
        if "extends" in data:
            ctx.check_ref("automation", data["extends"], set(), res.path, "/extends", "§5.4")
        if "worker" in data:
            ctx.check_worker(data["worker"], res.path, "/worker", "§5.4")
        if "stage" in data:
            _check_stage_ref(ctx, bp, data["stage"], res.path, "/stage", "§5.4")
        _check_required_repos(ctx, repos, data.get("requiredRepos"), res.path, "/requiredRepos")

        # 같은 automation 안의 인라인 schedule: name 을 생략할 수 있는 것은 최대 1개(SPEC §5.4)
        schedules = [
            (i, as_dict(as_dict(t).get("schedule")))
            for i, t in enumerate(as_list(data.get("triggers")))
            if isinstance(as_dict(t).get("schedule"), dict)
        ]
        unnamed = [i for i, s in schedules if not s.get("name")]
        if len(unnamed) > 1:
            ctx.error(
                "inv.schedule-name-missing",
                f"name 이 없는 인라인 schedule 이 {len(unnamed)}개입니다. 최대 1개만 생략할 수 있습니다.",
                res.path,
                "/triggers",
                "§5.4",
            )
        named = Counter(s["name"] for _, s in schedules if s.get("name"))
        for name, count in named.items():
            if count > 1:
                ctx.warning(
                    "inv.schedule-name-duplicate",
                    f"schedule 이름 '{name}' 이(가) {count}번 쓰였습니다(스펙은 유일성 여부를 정하지 않음).",
                    res.path,
                    "/triggers",
                    "ext",
                )


# --------------------------------------------------------------- §5.6 Webhooks
def _check_webhooks(ctx: Ctx) -> None:
    for res in ctx.tree.of_kind("webhook"):
        header = res.data.get("deliveryIdHeader")
        if not isinstance(header, str):
            continue
        if not _HEADER_TOKEN.match(header):
            ctx.error("inv.webhook-header-invalid", f"deliveryIdHeader '{header}' 은(는) 올바른 HTTP 헤더 이름이 아닙니다.", res.path, "/deliveryIdHeader", "§5.6")
        elif header.lower() in _CREDENTIAL_HEADERS:
            ctx.error(
                "inv.webhook-header-credential",
                f"deliveryIdHeader 는 자격 증명 헤더('{header}')일 수 없습니다.",
                res.path,
                "/deliveryIdHeader",
                "§5.6",
            )


# ---------------------------------------------------------------- §5.7 Scorers
def _check_scorers(ctx: Ctx, bp: BlueprintInfo) -> None:
    seen: dict[str, str] = {}
    for res in ctx.tree.of_kind("scorer"):
        data = res.data
        has_extends = "extends" in data
        name = data.get("name")
        if isinstance(name, str):
            if name in seen:
                ctx.error("inv.scorer-name-duplicate", f"scorer name '{name}' 이(가) {seen[name]} 와(과) 중복됩니다.", res.path, "/name", "§5.7")
            else:
                seen[name] = res.path
        if has_extends:
            ctx.check_ref("scorer", data["extends"], set(), res.path, "/extends", "§5.7")
        elif not (res.body or "").strip():
            ctx.error("inv.scorer-body-empty", "scorer 본문(채점 기준)은 비어 있을 수 없습니다.", res.path, spec="§5.7")

        ctx.check_runner(data.get("runner"), res.path, "/runner")
        for i, w in enumerate(as_list(data.get("workers"))):
            ctx.check_worker(w, res.path, f"/workers/{i}", "§5.7")
        for i, s in enumerate(as_list(data.get("stages"))):
            _check_stage_ref(ctx, bp, s, res.path, f"/stages/{i}", "§5.7")

        _check_labels(ctx, res)


def _check_labels(ctx: Ctx, res: Resource) -> None:
    labels = [as_dict(x) for x in as_list(res.data.get("labels"))]
    if not labels:
        return
    values = [l.get("value") for l in labels if isinstance(l.get("value"), str)]
    for value, count in Counter(values).items():
        if count > 1:
            ctx.error("inv.scorer-label-duplicate", f"label value '{value}' 이(가) {count}번 선언되었습니다(유일해야 함).", res.path, "/labels", "§5.7")
    passing = res.data.get("passingScore")
    scores = [l["score"] for l in labels if isinstance(l.get("score"), (int, float)) and not isinstance(l.get("score"), bool)]
    if isinstance(passing, (int, float)) and not isinstance(passing, bool) and scores:
        if not any(s >= passing for s in scores):
            ctx.error("inv.scorer-no-passing-label", f"passingScore({passing}) 이상인 label 이 하나도 없습니다.", res.path, "/labels", "§5.7")
        if not any(s < passing for s in scores):
            ctx.error("inv.scorer-no-failing-label", f"passingScore({passing}) 미만인 label 이 하나도 없습니다.", res.path, "/labels", "§5.7")


# ------------------------------------------------------------- §5.8 Benchmarks
def _check_benchmarks(ctx: Ctx, bp: BlueprintInfo) -> None:
    task_files: dict[str, set[str]] = {}
    for res in ctx.tree.of_kind("benchmark-task"):
        suite_slug, _, task_slug = res.name.partition("/")
        task_files.setdefault(suite_slug, set()).add(task_slug)

    seen_names: dict[str, str] = {}
    for res in ctx.tree.of_kind("benchmark-suite"):
        data = res.data
        suite_slug = res.name
        name = data.get("name")
        if isinstance(name, str):
            if name in seen_names:
                ctx.error("inv.suite-name-duplicate", f"suite name '{name}' 이(가) {seen_names[name]} 와(과) 중복됩니다.", res.path, "/name", "§5.8")
            else:
                seen_names[name] = res.path

        if "worker" in data:
            ctx.check_worker(data["worker"], res.path, "/worker", "§5.8")
        if "stage" in data:
            _check_stage_ref(ctx, bp, data["stage"], res.path, "/stage", "§5.8")

        listed = [t for t in as_list(data.get("tasks")) if isinstance(t, str)]
        files = task_files.get(suite_slug, set())
        for slug in listed:
            if slug not in files:
                ctx.error(
                    "inv.suite-task-missing-file",
                    f"tasks 의 '{slug}' 에 해당하는 benchmarks/{suite_slug}/tasks/{slug}.yaml 이 없습니다.",
                    res.path,
                    "/tasks",
                    "§5.8",
                )
        for slug in sorted(files - set(listed)):
            ctx.error(
                "inv.suite-task-unlisted",
                f"benchmarks/{suite_slug}/tasks/{slug}.yaml 이(가) suite.yaml 의 tasks 에 없습니다(정확히 한 번 있어야 함).",
                f"benchmarks/{suite_slug}/tasks/{slug}.yaml",
                spec="§5.8",
            )

        config_names = Counter()
        for i, cfg_raw in enumerate(as_list(data.get("configurations"))):
            cfg = as_dict(cfg_raw)
            if isinstance(cfg.get("name"), str):
                config_names[cfg["name"]] += 1
            for j, w in enumerate(as_list(cfg.get("workers"))):
                worker = as_dict(w).get("worker")
                if isinstance(worker, str) and worker not in ctx.local_worker_names:
                    ctx.error(
                        "inv.suite-config-worker-unknown",
                        f"configuration 이 참조하는 워커 '{worker}' 이(가) workers/ 에 없습니다.",
                        res.path,
                        f"/configurations/{i}/workers/{j}/worker",
                        "§5.8",
                    )
        for cfg_name, count in config_names.items():
            if count > 1:
                ctx.error("inv.suite-config-name-duplicate", f"configuration 이름 '{cfg_name}' 이(가) 중복됩니다.", res.path, "/configurations", "§5.8")


# ------------------------------------------------------------------- 진입점
def check_invariants(tree: FactoryTree) -> list[Diagnostic]:
    ctx = Ctx(tree)
    repos = _repos(ctx)
    bp = analyze_blueprint(ctx)  # 이름 중복, 도달성 등 §5.3
    _check_factory(ctx, repos)
    _check_imports(ctx)
    _check_workers(ctx, repos)
    _check_automations(ctx, repos, bp)
    _check_webhooks(ctx)
    _check_scorers(ctx, bp)
    _check_benchmarks(ctx, bp)
    return ctx.diags
