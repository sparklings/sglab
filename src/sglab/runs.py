"""`sglab runs`: 실행 기록(`.sglab-run/<id>/`)을 한 줄씩 요약한다. docs/decisions.md D33.

기록 폴더는 `meta.json`(시작 정보), `NN-<stage>-<kind>.json`(호출·게이트 기록), 끝까지 갔을 때만 `run.json`(결과)을
가진다. 이 모듈은 읽기만 한다. 파일을 고치거나 지우지 않는다.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

_LOG_NAME = re.compile(r"^(\d+)-(.+)-(work|gate|decide)\.json$")
REVIEW_STAGE = "review"  # 검토 결과(verdicts)를 모아 볼 stage 이름
RECORD_SCHEMA_VERSION = 1  # 기록 파일(meta·run·호출 기록)의 형식 버전(D61). 없으면 0(옛 기록)으로 읽는다


@dataclass
class RunSummary:
    id: str
    log_dir: str  # 기록 폴더의 절대 경로
    request: str = ""
    status: str = "incomplete"  # run.json 의 status, 없으면 incomplete(중단됨)
    path: list[str] = field(default_factory=list)  # 방문한 stage 순서
    loops: int = 0  # 다시 방문한 횟수(방문 수 - 서로 다른 stage 수)
    verdicts: list[str] = field(default_factory=list)  # review 를 떠날 때 고른 대상들
    calls: int = 0
    cost: float = 0.0
    replayed: int = 0  # 이어하기로 재사용한 호출 수
    new_cost: float | None = None  # 이어하기 때 이번 실행에서 새로 쓴 비용
    commit: str | None = None  # 산출물 스냅숏 커밋(D36)
    tag: str | None = None  # `run/<id>`
    release: str | None = None  # 릴리즈한 버전(v0.N), 없으면 None
    started_at: str = ""
    model: str = ""
    # 운영 지표용(D61)
    rejections: int = 0  # 리뷰가 이미 지나온 stage 로 되돌린(수정 요청) 횟수
    verify_failures: int = 0
    warnings: int = 0  # 마지막 verify 의 막지 않는 점검 실패(회귀 경고 등) 수
    failed_calls: int = 0
    overshoot: float = 0.0
    message: str = ""
    schema_version: int = 0
    project: str = ""  # 일한 결과물 폴더 이름(기록 meta 의 workdir 마지막 이름, D69). 옛 기록은 workspace
    models: list[dict] = field(default_factory=list)  # 실제로 쓴 모델과 비용(D67), 비용 큰 순. 모델을 안 정했을 때 기본 모델이 무엇이었는지 보인다

    def to_dict(self) -> dict:
        d = asdict(self)
        d["logDir"], d["newCost"], d["startedAt"] = d.pop("log_dir"), d.pop("new_cost"), d.pop("started_at")
        d["verifyFailures"], d["failedCalls"] = d.pop("verify_failures"), d.pop("failed_calls")
        d["overshootUsd"], d["schemaVersion"] = d.pop("overshoot"), d.pop("schema_version")
        return d


def _read_json(p: Path) -> dict:
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _log_files(d: Path) -> list[tuple[int, str, str, Path]]:
    out = []
    for p in d.iterdir():
        m = _LOG_NAME.match(p.name)
        if m:
            out.append((int(m.group(1)), m.group(2), m.group(3), p))
    return sorted(out)


def call_index(d: Path) -> list[dict]:
    """호출(work·decide) 기록 한 줄 요약. 화면의 "호출 기록" 목록용(D50). 오류로 끝난 호출도 보인다."""
    out = []
    for _, stage, kind, p in _log_files(d):
        if kind not in ("work", "decide"):
            continue
        data = _read_json(p)
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        trace = data.get("trace") if isinstance(data.get("trace"), list) else []
        out.append({
            "file": p.name, "stage": stage, "kind": kind, "costUsd": float(data.get("costUsd") or 0.0),
            "durationMs": int(data.get("durationMs") or 0), "costBasis": data.get("costBasis"),
            "inputTokens": int(usage.get("inputTokens") or 0), "outputTokens": int(usage.get("outputTokens") or 0),
            "toolCalls": sum(1 for x in trace if isinstance(x, dict) and x.get("kind") == "tool"),
            "error": data.get("error"), "tool": data.get("tool"),
        })
    return out


def _count_quality(s: RunSummary, steps: list[dict]) -> None:
    """리뷰 반려·verify 실패·회귀 경고를 센다(D61)."""
    order = [str(x.get("stage")) for x in steps]
    upstream = set(order[:order.index(REVIEW_STAGE)]) if REVIEW_STAGE in order else set()  # 처음 리뷰하기 전에 지나온 stage 로 돌아가면 수정 요청
    last_checks: list = []
    for x in steps:
        stage = x.get("stage")
        if stage == REVIEW_STAGE and x.get("chosen") in upstream:
            s.rejections += 1
        data = (x.get("run") or {}).get("data") if isinstance(x.get("run"), dict) and x["run"].get("tool") == "verify" else None
        if isinstance(data, dict):
            if not data.get("passed", True):
                s.verify_failures += 1
            last_checks = data.get("checks") or []
    s.warnings = sum(1 for c in last_checks if isinstance(c, dict) and not c.get("ok", True) and not c.get("blocking", True))


def _models_used(logs: list[tuple[str, str, dict]]) -> list[dict]:
    """호출 기록의 `models`(모델별 사용량)를 모아 모델별 비용 합계를 비용 큰 순으로 돌려준다(D67)."""
    total: dict[str, float] = {}
    for _, kind, data in logs:
        if kind not in ("work", "decide") or not isinstance(data.get("models"), list):
            continue
        for m in data["models"]:
            if isinstance(m, dict) and m.get("model"):
                total[str(m["model"])] = total.get(str(m["model"]), 0.0) + float(m.get("costUsd") or 0.0)
    return [{"model": k, "costUsd": round(v, 6)} for k, v in sorted(total.items(), key=lambda kv: -kv[1])]


def summarize_run(d: Path) -> RunSummary:
    meta, result = _read_json(d / "meta.json"), _read_json(d / "run.json")
    s = RunSummary(id=d.name, log_dir=str(d.resolve()), request=str(meta.get("request", "")),
                   started_at=str(meta.get("startedAt", "")), model=str(meta.get("model") or ""),
                   project=Path(str(meta["workdir"])).name if meta.get("workdir") else "")
    logs = [(stage, kind, _read_json(p)) for _, stage, kind, p in _log_files(d)]
    s.models = _models_used(logs)
    called = [(stage, kind, data) for stage, kind, data in logs if kind in ("work", "decide") and not data.get("error")]
    steps = result.get("steps")
    if isinstance(steps, list):
        s.status = str(result.get("status", "completed"))
        s.path = [str(x.get("stage", "?")) for x in steps if isinstance(x, dict) and not x.get("isScope")]
        s.verdicts = [str(x.get("chosen")) for x in steps if isinstance(x, dict) and x.get("stage") == REVIEW_STAGE and x.get("chosen")]
        run = result.get("run") if isinstance(result.get("run"), dict) else {}
        s.calls = int(run.get("agentCalls", len(called)))
        s.cost = float(run.get("totalCostUsd") or 0.0)
        s.replayed = int(run.get("replayedCalls", 0))
        s.failed_calls = int((run.get("failedCalls") or {}).get("count", 0)) if isinstance(run.get("failedCalls"), dict) else 0
        s.overshoot = float(run.get("overshootUsd") or 0.0)
        s.message = str(result.get("message") or "")
        s.schema_version = int(result.get("schemaVersion") or 0)
        _count_quality(s, [x for x in steps if isinstance(x, dict)])
        s.new_cost = run.get("newCostUsd")
        dv = result.get("deliverable") if isinstance(result.get("deliverable"), dict) else {}
        s.commit, s.tag = dv.get("commit"), dv.get("tag")
        for x in steps:  # 릴리즈 stage 는 run.data 에 버전을 남긴다(D37)
            data = (x.get("run") or {}).get("data") if isinstance(x, dict) else None
            if isinstance(data, dict) and data.get("version"):
                s.release = str(data["version"])
    else:  # 중단된 기록: 로그 파일로 짐작한다(work 로그가 stage 방문 하나)
        s.path = [stage for stage, kind, _ in logs if kind == "work"]
        s.calls = len(called)
        s.cost = sum(float(data.get("costUsd") or 0.0) for _, _, data in called)
    s.loops = max(0, len(s.path) - len(set(s.path)))
    end = _read_json(d / "job-end.json")  # 웹에서 중단했거나 서버가 죽어 끊긴 실행의 표지(D45)
    if end.get("status") in ("cancelled", "interrupted") and s.status != "completed":
        run_json = d / "run.json"
        if not run_json.exists() or (d / "job-end.json").stat().st_mtime >= run_json.stat().st_mtime:
            s.status = str(end["status"])  # 표지가 마지막 결과보다 나중일 때만(그 뒤에 이어한 결과가 있으면 그것을 따른다)
    return s


def list_runs(log_dir: Path, limit: int | None = None) -> list[RunSummary]:
    """최신 실행부터. `meta.json` 이 없는 폴더(옛 기록·잡동사니)는 건너뛴다."""
    if not log_dir.is_dir():
        return []
    dirs = sorted((p for p in log_dir.iterdir() if (p / "meta.json").is_file()), key=lambda p: p.name, reverse=True)
    return [summarize_run(p) for p in dirs[:limit]]


def format_runs(runs: list[RunSummary]) -> str:
    lines = []
    for r in runs:
        req = r.request.replace("\n", " ")
        req = req if len(req) <= 40 else req[:39] + "…"
        extra = f", 재사용 {r.replayed}회·이번 ${r.new_cost:.4f}" if r.replayed and r.new_cost is not None else ""
        lines.append(f"{r.id}  {r.status:<13} ${r.cost:.4f}  호출 {r.calls}  루프 {r.loops}{extra}")
        lines.append(f"    경로: {' → '.join(r.path) or '(없음)'}")
        if r.models:
            lines.append("    모델: " + ", ".join(f"{m['model']} ${m['costUsd']:.4f}" for m in r.models) + ("" if r.model else "  (모델 미지정 — CLI 기본)"))
        if r.tag or r.release:
            lines.append(f"    산출물: {r.tag or '-'}" + (f"  커밋 {r.commit[:8]}" if r.commit else "") + (f"  릴리즈 {r.release}" if r.release else ""))
        if r.verdicts:
            lines.append(f"    검토 결과: {' → '.join(r.verdicts)}")
        lines.append(f"    요청: {req}")
    return "\n".join(lines)


def plan_prune(log_dir: Path, keep: int, include_incomplete: bool = False) -> list[RunSummary]:
    """최신 `keep` 개를 빼고 지울 후보를 돌려준다. 끝까지 가지 못한(이어할 수 있는) 기록은 기본으로 남긴다."""
    if keep < 1:
        raise ValueError("keep 은 1 이상이어야 합니다(가장 최근 실행은 지우지 않는다)")
    older = list_runs(log_dir)[keep:]
    return [r for r in older if include_incomplete or r.status not in ("incomplete", "cancelled", "interrupted")]


def prune(log_dir: Path, runs: list[RunSummary]) -> int:
    """후보 기록 폴더를 지운다. `log_dir` 바로 아래이고 `meta.json` 이 있는 폴더만 지운다."""
    root = log_dir.resolve()
    done = 0
    for r in runs:
        target = Path(r.log_dir)
        if target.parent != root or not (target / "meta.json").is_file():
            continue
        shutil.rmtree(target)
        done += 1
    return done
