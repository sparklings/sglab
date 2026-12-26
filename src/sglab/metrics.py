"""운영 지표와 알림(P5, docs/decisions.md D61). 실행 요약(`RunSummary.to_dict()`)만 읽는다. 파일을 고치지 않는다."""

from __future__ import annotations

# 사람이 봐야 하는 실패 상태(사용자가 직접 취소한 것과 게이트 대기는 제외한다).
ALERT_STATUSES = {
    "cost-limit": "상한을 올려 이어하기(--resume)하거나, 요청을 줄여 다시 시작하세요.",
    "agent-timeout": "--stage-timeout 을 늘리거나 요청을 쪼갠 뒤 이어하기(--resume)하세요.",
    "agent-error": "에이전트 설정·연결을 확인(sglab settings test)한 뒤 이어하기하세요.",
    "agent-not-found": "에이전트 명령이 설치되어 있는지 확인(sglab settings detect)하세요.",
    "step-limit": "방문 상한에 닿았습니다. 같은 단계가 반복되는지 보고, 필요하면 --max-steps 를 올려 이어하기하세요.",
    "review-limit": "리뷰가 같은 수정 요청을 반복했습니다. 요청·환경 문제인지 보고 풀었으면 이어하기하세요.",
    "blocked": "에이전트가 막혔다고 보고했습니다. 문제를 풀고 이어하기(--resume)하세요.",
    "verify-failed": "verify 가 반복해서 실패했습니다. 실패한 점검을 확인하세요.",
    "resume-mismatch": "기록과 팩토리 정의가 어긋나 이어갈 수 없습니다. 새로 시작하세요.",
    "interrupted": "서버가 끊겨 중단됐습니다. 이어하기(--resume)로 계속할 수 있습니다.",
}
RECENT = 10  # 알림은 최신 N 개 실행에서만 올린다(오래된 실패가 배너를 영원히 차지하지 않게)
UNFINISHED = {"incomplete", "gate-pending", "running", "queued"}  # 끝나지 않은 실행은 완료율 분모에서 뺀다


def _money(v: object) -> str:
    return f"${float(v or 0):.4f}"


def compute_alerts(runs: list[dict]) -> list[dict]:
    """최신 실행부터 RECENT 개 중 실패 상태인 것들. `runs` 는 최신 순이다."""
    out = []
    for r in runs[:RECENT]:
        status = str(r.get("status"))
        if status not in ALERT_STATUSES or r.get("running"):
            continue
        detail = str(r.get("message") or "").strip().splitlines()[0][:200] if r.get("message") else ""
        if r.get("overshootUsd"):
            detail = (detail + " " if detail else "") + f"(비용 상한을 {_money(r['overshootUsd'])} 넘겼습니다)"
        out.append({"runId": r["id"], "status": status, "hint": ALERT_STATUSES[status], "detail": detail, "cost": r.get("cost", 0)})
    return out


def _ratio(count: int, of: int) -> dict:
    return {"count": count, "of": of}


def compute_metrics(runs: list[dict]) -> dict:
    """실행 전체의 요약 숫자. `runs` 는 최신 순."""
    counts: dict[str, int] = {}
    for r in runs:
        counts[str(r.get("status"))] = counts.get(str(r.get("status")), 0) + 1
    reached = lambda stage: [r for r in runs if stage in (r.get("path") or [])]  # noqa: E731
    review, verify = reached("review"), reached("verify")
    finished = [r for r in runs if r.get("status") not in UNFINISHED]
    done = [r for r in runs if r.get("status") == "completed"]
    ordered = list(reversed(runs))  # 오래된 것부터
    return {
        "runs": len(runs),
        "statusCounts": counts,
        "completion": _ratio(len(done), len(finished)),
        "reviewRejection": _ratio(sum(1 for r in review if r.get("rejections")), len(review)),
        "verifyFailure": _ratio(sum(1 for r in verify if r.get("verifyFailures")), len(verify)),
        "regressionWarning": _ratio(sum(1 for r in verify if r.get("warnings")), len(verify)),
        "failedCallRuns": sum(1 for r in runs if r.get("failedCalls")),
        "avgCostCompleted": sum(float(r.get("cost") or 0) for r in done) / len(done) if done else None,
        "costTrend": [{"id": r["id"], "cost": float(r.get("cost") or 0), "status": r.get("status")} for r in ordered[-RECENT:]],
        "legacyRecords": sum(1 for r in runs if not r.get("schemaVersion")),
    }
