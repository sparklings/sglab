"""실행의 진행 상태: stage 흐름, 지금 단계, 경과 시간, 지금 필요한 조치. docs/decisions.md D46.

기록 폴더의 파일(호출 로그, progress.log, run.json, job.json, job-end.json)과 팩토리의 stage 순서만 읽는다. 에이전트를 부르지 않는다.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from ruamel.yaml import YAML

from .runs import _log_files, _read_json, summarize_run

_FAILED_HINT = "이어하기로 다시 시도할 수 있습니다."


def _blueprint_stages(root: str) -> list[str]:
    """팩토리 `blueprint.stages` 의 이름을 선언 순서대로. 읽지 못하면 빈 목록."""
    try:
        data = YAML(typ="safe").load((Path(root) / "factory.yaml").read_text(encoding="utf-8"))
        return [str(k) for k in data["blueprint"]["stages"]]
    except Exception:  # noqa: BLE001 - 표시용이라 팩토리를 못 읽어도 방문한 stage 로 대신한다
        return []


def _open_stage(progress: Path) -> str | None:
    """progress.log 에서 시작(▶)했지만 아직 끝(✓)나지 않은 마지막 stage."""
    try:
        lines = progress.read_bytes().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    open_stage = None
    for line in lines:
        text = line.strip()
        if text.startswith("▶ "):
            parts = text[2:].split()
            open_stage = parts[0] if parts else None
        elif text.startswith("✓ ") and open_stage:
            parts = text[2:].split()
            if parts and parts[0] == open_stage:
                open_stage = None
    return open_stage


def _parse_time(value: object) -> float | None:
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return None


def compute_flow(d: Path, *, running: bool, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    meta, result = _read_json(d / "meta.json"), _read_json(d / "run.json")
    status = summarize_run(d).status
    visits: dict[str, dict] = {}
    order: list[str] = []
    last_log_time = 0.0
    for _, stage, kind, path in _log_files(d):
        if kind != "work":
            continue
        data = _read_json(path)
        item = visits.setdefault(stage, {"visits": 0, "cost": 0.0, "seconds": 0.0})
        item["visits"] += 1
        item["cost"] += float(data.get("costUsd") or 0.0)
        item["seconds"] += float(data.get("durationMs") or 0.0) / 1000.0
        if stage not in order:
            order.append(stage)
        try:
            last_log_time = max(last_log_time, path.stat().st_mtime)
        except OSError:
            pass
    names = _blueprint_stages(str(meta.get("root", "")))
    names += [s for s in order if s not in names]  # 팩토리를 못 읽거나 목록에 없는 stage 도 보인다
    pending = result.get("pendingGate") if isinstance(result.get("pendingGate"), dict) else None

    current: str | None = None
    if running:
        current = _open_stage(d / "progress.log")
    elif status == "gate-pending" and pending:
        current = str(pending.get("stage")) or None

    finished = status == "completed" and not running
    stages = []
    for name in names:
        v = visits.get(name)
        if name == current:
            state = "current"
        elif v:
            state = "done"
        else:
            state = "skipped" if finished else "todo"
        stages.append({"name": name, "state": state, "visits": v["visits"] if v else 0, "cost": v["cost"] if v else 0.0, "seconds": v["seconds"] if v else 0.0})

    if running:
        action = {"kind": "running", "text": f"{current or '시작 준비'} 단계를 실행 중입니다."}
    elif status == "gate-pending" and pending:
        action = {"kind": "gate", "text": f"게이트 '{pending.get('gate')}' 응답이 필요합니다(stage {pending.get('stage')})."}
    elif status == "completed":
        action = {"kind": "done", "text": "완료했습니다."}
    elif status in ("cancelled", "interrupted", "incomplete"):
        why = {"cancelled": "사용자가 중단했습니다", "interrupted": "서버가 끊겨 중단됐습니다"}.get(status, "끝까지 가지 못했습니다")
        action = {"kind": "stopped", "text": f"{why}. {_FAILED_HINT}"}
    elif status == "review-limit":
        action = {"kind": "failed", "text": "리뷰가 같은 수정 요청을 반복해 멈췄습니다. 요청이나 환경에 사람이 풀어야 할 문제가 있는지 보고, 풀었으면 이어하기로 다시 시도하세요."}
    elif status == "blocked":
        action = {"kind": "failed", "text": "에이전트가 막혀 사람이 중단했습니다. 문제를 풀었다면 이어하기로 다시 시도할 수 있습니다."}
    else:
        action = {"kind": "failed", "text": f"{status} 상태로 멈췄습니다. {_FAILED_HINT}"}

    started = _parse_time(_read_json(d / "job.json").get("startedAt")) or _parse_time(meta.get("startedAt"))
    return {
        "stages": stages,
        "current": current,
        "action": action,
        "status": status,
        "elapsedSec": round(now - started) if running and started else None,
        "stageElapsedSec": round(now - (last_log_time or started or now)) if running and current else None,
        "totalCost": round(sum(s["cost"] for s in stages), 4),
    }
