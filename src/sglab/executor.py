"""에이전트 실행기: blueprint 를 따라가며 각 stage 를 실제 에이전트로 실행한다. (docs/decisions.md D26~D30)

runtime.simulate 의 `Executor` 구현이다. stage 하나는 `claude -p` 한 번이고(세션은 남기지 않는다),
stage 사이의 전달은 에이전트가 쓴 `summary` 로만 한다. 호출은 agent.py 가 하고, 여기서는 프롬프트·스키마·게이트·기록을 맡는다.

- 전이 선택: 에이전트가 구조화 응답의 `next` 로 고른다. 후보가 하나뿐이면 묻지 않는다. 게이트가 있는 stage 는
  사람의 응답을 받은 **뒤에** 별도의 읽기 전용 호출(decide)로 고른다(응답이 분기를 좌우할 수 있으므로).
- 게이트: 조건(`when`)이 없으면 항상, 있으면 에이전트가 `openGates` 로 판단해 열고, 사람이 터미널에서 응답한다.
  응답이 없으면(EOF 등) `gate-pending` 으로 멈춘다.
- 기록: `log_dir` 에 호출마다 JSON 한 개(프롬프트, 응답, 비용, 거부된 도구 호출)를 남긴다.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .agent import READ_TOOLS, AgentConfig, AgentError, AgentResult, bash_allow_for, tools_for_role
from .backends import call_backend
from .context import as_dict
from .loader import load_factory
from .release import BUMPS, make_release
from .runs import RECORD_SCHEMA_VERSION
from .runtime import ExecutionStop, ScenarioError, StageContext, StageOutcome
from .verify import run_verify

_GATE_RETRIES = 3
_NOTE_HEAD_MAX, _NOTE_SECTION_MAX = 600, 240  # 릴리즈 노트 머리말·섹션 길이 상한(D60 보강). 전문은 실행 기록에 남는다


def _clip(text: str, limit: int) -> str:
    """공백을 정리하고 limit 자를 넘으면 단어(공백) 경계에서 잘라 `…` 를 붙인다."""
    text = text.strip()
    if len(text) <= limit:
        return text  # 짧으면 줄 구성(목록 등)을 그대로 둔다
    flat = " ".join(text.split())
    cut = flat[:limit]
    if " " in cut[limit // 2:]:
        cut = cut[:cut.rindex(" ")]
    return cut.rstrip(" ,;:") + "…"


RELEASE_APPROVAL = "release_approval"  # 릴리즈 노트·버전 올림을 정하는 stage 이름(D60)
_MAX_BLOCKED_ROUNDS = 3  # 한 stage 에서 막혔다고 보고해 사람의 지시를 받는 최대 횟수(D58)

AgentFn = Callable[..., AgentResult]
RETRYABLE = ("agent-error", "agent-timeout")  # agent-not-found 처럼 다시 해도 소용없는 실패는 재시도하지 않는다
# 에이전트 없이 sglab 이 직접 실행하는 stage 의 worker 역할(D37): verify 는 점검, custom 은 릴리즈.
TOOL_ROLES = ('verify', 'custom')


def check_workdir(workdir: Path, factory_root: Path) -> Path:
    """작업 폴더가 팩토리 정의와 겹치거나 파일 시스템 루트면 거부한다(에이전트가 정의나 소스를 고치지 못하게)."""
    wd, fr = workdir.resolve(), factory_root.resolve()
    if wd.parent == wd:
        raise ScenarioError("작업 폴더가 파일 시스템 루트입니다.")
    if fr == wd or fr.is_relative_to(wd) or wd.is_relative_to(fr):
        raise ScenarioError(f"작업 폴더({wd})가 팩토리 정의({fr})와 겹칩니다. 에이전트가 정의를 고칠 수 있어 거부합니다.")
    return wd


def timed_input(prompt: str, timeout: float | None, input_fn: Callable[[str], str] = input) -> str:
    """`input` 에 제한 시간을 둔다. 시간 안에 답이 없으면 EOFError(게이트는 gate-pending 으로 멈추고 이어하기로 답할 수 있다).

    입력 대기는 데몬 스레드에서 하고, 시간이 지나면 그 스레드는 버린다(프로세스가 끝나면 함께 사라진다).
    """
    if timeout is None:
        return input_fn(prompt)
    box: dict = {}

    def read() -> None:
        try:
            box["value"] = input_fn(prompt)
        except BaseException as err:  # noqa: BLE001 - 읽는 쪽 스레드로 그대로 전달한다
            box["error"] = err

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise EOFError(f"{timeout:g}초 안에 응답이 없었습니다.")
    if "error" in box:
        raise box["error"]
    return box["value"]


@dataclass
class Replay:
    """이전 실행의 기록(호출 결과와 게이트 응답)을 순서대로 담는다. 이어하기가 이 결과를 다시 쓴다(D31)."""

    events: list[dict] = field(default_factory=list)  # {"kind": work|decide|gate, "stage", ...}
    last_seq: int = 0  # 기록 파일의 가장 큰 번호(오류 기록 포함). 새 기록은 이 번호 다음부터 붙는다.
    failed: list[dict] = field(default_factory=list)  # 실패한 호출 기록의 {costUsd(None=알 수 없음), usage}(D59)


def load_replay(log_dir: Path | None) -> Replay:
    """기록 폴더의 `NN-<stage>-<kind>.json` 을 번호 순으로 읽는다. 오류로 끝난 호출은 다시 실행하도록 건너뛴다."""
    replay = Replay()
    if log_dir is None or not Path(log_dir).is_dir():
        return replay
    numbered = []
    for path in Path(log_dir).glob("*.json"):
        m = re.match(r"(\d+)-", path.name)
        if m:  # meta.json, run.json 은 번호가 없다
            numbered.append((int(m.group(1)), path))
    for n, path in sorted(numbered):
        replay.last_seq = max(replay.last_seq, n)
        data = json.loads(path.read_text(encoding="utf-8"))
        if "error" in data:
            replay.failed.append({"costUsd": data.get("costUsd"), "usage": dict(data.get("partialUsage") or {})})
            continue
        kind = data.get("kind")
        if kind == "gate":
            replay.events.append({"kind": "gate", "stage": data["stage"], "gate": data["gate"], "answer": data["answer"]})
        elif kind in ("work", "decide"):
            result = AgentResult(
                text=data.get("text") or "", structured=data.get("structured"), cost_usd=float(data.get("costUsd") or 0.0),
                duration_ms=int(data.get("durationMs") or 0), turns=int(data.get("turns") or 0),
                denials=list(data.get("denials") or []), session_id="",
                usage=dict(data.get("usage") or {}), models=list(data.get("models") or []),
                cost_basis=str(data.get("costBasis") or "unknown"), stop_reason=str(data.get("stopReason") or ""),
                trace=list(data.get("trace") or []), list_cost_usd=float(data.get("listCostUsd") or 0.0),
            )
            replay.events.append({"kind": kind, "stage": data["stage"], "result": result})
    return replay


class AgentExecutor:
    def __init__(
        self,
        *,
        config: AgentConfig,
        request: str,
        factory_root: Path,
        workers: dict[str, dict],
        skills: list[tuple[str, str, str | None]],
        log_dir: Path | None = None,
        ask: Callable[[str], str] | None = None,
        progress: Callable[[str], None] | None = None,
        agent: AgentFn = call_backend,
        gate_answers: dict[str, list[str]] | None = None,
        replay: Replay | None = None,
        verify_fn: Callable[..., Any] | None = None,
        release_fn: Callable[..., dict] | None = None,
        max_cost: float | None = None,
        retries: int = 0,
        max_verify_failures: int = 3,
        max_review_rounds: int = 4,
        gate_timeout: float | None = None,
        sleep: Callable[[float], None] = time.sleep,
        checks_since: float | None = None,
    ):
        if max_cost is not None and max_cost <= 0:
            raise ValueError("max_cost 는 0 보다 커야 합니다.")
        if retries < 0 or max_verify_failures < 1 or max_review_rounds < 1:
            raise ValueError("retries 는 0 이상, max_verify_failures·max_review_rounds 는 1 이상이어야 합니다.")
        self.max_review_rounds = max_review_rounds
        self.checks_since = checks_since  # 확인 시나리오로 인정할 SPEC.md 의 최소 수정 시각(실행 시작 시각, D71)
        self.max_cost, self.retries, self.max_verify_failures, self.sleep = max_cost, retries, max_verify_failures, sleep
        self.config = config
        self.verify_fn, self.release_fn = verify_fn, release_fn  # None 이면 호출 시점의 run_verify·make_release(테스트에서 바꿔 끼울 수 있게)
        self.request = request.strip()
        self.factory_root = factory_root
        self.workers = workers  # 이름 -> {"role", "body"}
        self.skills = skills  # (이름, 본문, 소유 worker 또는 None=공용)
        self.log_dir = log_dir
        # 호출 시점의 input 을 쓴다(테스트에서 바꿔 끼울 수 있게). gate_timeout 이 있으면 시간 안에 답이 없을 때 EOF 로 보고 멈춘다(D41).
        self.ask = ask or (lambda prompt: timed_input(prompt, gate_timeout, input_fn=lambda q: input(q)))
        self.say = progress or (lambda msg: print(msg, file=sys.stderr, flush=True))
        self.agent = agent
        # 미리 지정한 게이트 응답(게이트 이름 -> 방문할 때마다 앞에서부터 하나씩 소비). 소진되면 사람에게 묻는다.
        self._preset = {k: list(v) for k, v in (gate_answers or {}).items()}
        self.total_cost = 0.0
        self.calls = 0
        self._events = list(replay.events) if replay else []  # 아직 재생하지 않은 이전 기록
        self._seq = replay.last_seq if replay else 0  # 기록 파일 번호(호출·게이트 응답마다 1씩)
        self.replayed = 0
        self._bump: str | None = None  # release_approval 이 제안한 버전 올림(게이트에서 사람에게 보인다, D60)
        self._decisions: list[str] = []  # 방금 끝난 작업 호출이 보고한 해석(N7). gate() 가 사람에게 보여 준다
        self.pending_gate: dict | None = None  # gate-pending 으로 멈췄을 때 기다리는 게이트(웹 UI 가 응답 폼을 만든다)
        self.replayed_cost = 0.0
        self.failed_calls = 0  # 실패한 호출(재시도 포함)의 수와 비용(D59)
        self.failed_known_cost = 0.0
        self.failed_unknown = 0  # 비용을 알 수 없는 실패 호출 수
        self.failed_usage: dict[str, int] = {}
        self._avg_cost_floor = 0.0
        self._was_replay = False
        self.usage_total: dict[str, int] = {}  # 호출 전체의 토큰 합계(이어하기로 재사용한 호출 포함, D49)
        self.cost_bases: set[str] = set()
        for f in (replay.failed if replay else []):  # 이어하기: 이전 실행의 실패 비용도 누적에 넣는다
            self._record_failure(f.get("costUsd"), f.get("usage") or {}, replayed=True)

    @classmethod
    def from_factory(cls, root: str | Path, **kwargs: Any) -> AgentExecutor:
        root = Path(root)
        tree = load_factory(root)
        workers = {r.name: {"role": r.data.get("workerRole"), "body": r.body or ""} for r in tree.of_kind("worker")}
        skills: list[tuple[str, str, str | None]] = []
        for r in tree.of_kind("skill"):
            parts = r.name.split("/")
            owner = parts[1] if parts[0] == "workers" and len(parts) > 1 else None
            skills.append((r.name, r.body or "", owner))
        return cls(factory_root=root, workers=workers, skills=skills, **kwargs)

    # ---- Executor 프로토콜 ----
    def summary(self) -> dict:
        out = {"totalCostUsd": round(self.total_cost, 6), "agentCalls": self.calls}
        if self.usage_total:
            out |= {"usage": dict(self.usage_total), "costBasis": ",".join(sorted(self.cost_bases)) or "unknown"}
        if self.replayed:  # 이어하기: 누적 값과 이번 실행에서 새로 쓴 비용을 구분한다
            out |= {"replayedCalls": self.replayed, "newCostUsd": round(self.total_cost - self.replayed_cost, 6)}
        if self.failed_calls:  # 실패한 호출의 비용은 totalCostUsd 에 이미 들어 있다(알 수 있는 만큼). 모르는 호출은 추정치를 따로 보인다
            out["failedCalls"] = {
                "count": self.failed_calls, "knownCostUsd": round(self.failed_known_cost, 6), "unknownCostCalls": self.failed_unknown,
                "usage": dict(self.failed_usage), "estimatedUnknownCostUsd": round(self._unknown_estimate(), 6),
            }
        if self.max_cost is not None and self.total_cost > self.max_cost:
            out["overshootUsd"] = round(self.total_cost - self.max_cost, 6)
        return out

    def _record_failure(self, cost: float | None, usage: dict, *, replayed: bool = False) -> None:
        self.failed_calls += 1
        if cost is None:
            self.failed_unknown += 1
        else:
            self.failed_known_cost += cost
            self.total_cost += cost
            if replayed:
                self.replayed_cost += cost
        for k, v in usage.items():
            self.failed_usage[k] = self.failed_usage.get(k, 0) + int(v or 0)

    def _unknown_estimate(self) -> float:
        """비용을 알 수 없는 실패 호출의 추정액: 이번 실행에서 끝난 호출의 평균 비용(없으면 0) × 호출 수. 합계에는 더하지 않는다."""
        done = self.calls - self.replayed - self.failed_calls
        base = (self.total_cost - self.failed_known_cost) / done if done > 0 else 0.0
        return base * self.failed_unknown

    def run_stage(self, ctx: StageContext) -> StageOutcome:
        role = self.workers.get(ctx.worker, {}).get("role")
        if role in TOOL_ROLES:
            return self._tool_stage(ctx, role)
        gates = as_dict(ctx.stage.get("gates"))
        always = [g for g, d in gates.items() if not as_dict(d).get("when")]
        conditional = [g for g in gates if g not in always]
        candidates = [e["stage"] for e in ctx.edges]
        ask_next = isinstance(ctx.stage.get("to"), list) and len(candidates) > 1 and not gates

        props: dict[str, Any] = {"summary": {"type": "string"}}
        required = ["summary"]
        if conditional:
            props["openGates"] = {"type": "array", "items": {"type": "string", "enum": conditional}}
            required.append("openGates")
            props["decisions"] = {"type": "array", "items": {"type": "string"}}  # 요청의 충돌·모호함을 혼자 해석한 내용(N7)
            required.append("decisions")
        if ask_next:
            props["next"] = {"type": "string", "enum": candidates}
            required.append("next")
        if ctx.name == RELEASE_APPROVAL:  # 버전 올림 제안(D60)
            props["bump"] = {"type": "string", "enum": list(BUMPS)}
            required.append("bump")
        schema = {"type": "object", "properties": props, "required": required}

        tools = tools_for_role(role)
        editable = "Edit" in tools or "Write" in tools
        if editable:  # 막힘 보고(D58): 풀 수 없는 일을 review 반려 순환으로 돌리지 않고 사람에게 올린다
            props["blocked"] = {"type": "string"}
        prompt = self._work_prompt(ctx, gates, always, conditional, ask_next)
        if ctx.name == RELEASE_APPROVAL:
            prompt += ("\n\n# 버전 올림(bump)\nbump 에 이번 릴리즈의 버전 올림을 제안한다. patch: 버그 수정·문구·내부 정리처럼 사용자가 쓰는 기능이 늘거나 "
                       "달라지지 않는 변경. minor: 기능 추가·동작 변경(회귀 검사 경고가 있으면 minor). 헷갈리면 minor. 사람이 게이트에서 바꿀 수 있다.")
        if editable:
            prompt += ("\n\n# 막혔을 때\n요청을 끝낼 수 없어 **사람의 결정·도움이 필요하면**(없는 패키지, 접근할 수 없는 것, 서로 양립하지 않는 요구 등) "
                       "스스로 우회하거나 가짜로 채우지 말고 blocked 에 사유를 한두 문장으로 적는다. **실제로 이 단계의 일을 끝낼 수 없을 때만** 쓴다: "
                       "일을 끝냈고 우려나 확인하지 못한 점만 있다면 blocked 가 아니라 summary 에 적는다. 막히지 않았다면 빈 문자열이거나 생략한다.")
        result = self._call(ctx, "work", prompt, self._system(ctx), tools, schema)
        data = result.structured or {}
        cost, duration, turns, denials = result.cost_usd, result.duration_ms, result.turns, list(result.denials)
        guidance: list[str] = []
        blocked = str(data.get("blocked") or "").strip() if editable else ""
        rounds = 0
        while blocked:
            rounds += 1
            if rounds > _MAX_BLOCKED_ROUNDS:
                raise ExecutionStop("blocked", f"stage '{ctx.name}' 이 사람의 지시를 {_MAX_BLOCKED_ROUNDS}번 받고도 막혀 있어 멈췄습니다. 마지막 사유: {blocked}")
            answer = self.gate(ctx, "blocked", {
                "prompt": f"stage '{ctx.name}' 의 에이전트가 막혔다고 보고했습니다. 사유:\n\n{blocked}\n\n해결 방법을 지시하거나(그대로 다시 시도하려면 'approved'), 중단하려면 'abort' 라고 답하세요.",
                "outputs": "'approved'(그대로 다시 시도), 'abort'(중단), 또는 해결 방법을 적은 지시",
            })
            if answer.strip().lower().startswith("abort"):
                raise ExecutionStop("blocked", f"stage '{ctx.name}' 이 막혀 사람이 중단했습니다. 사유: {blocked}")
            text_answer = re.sub(r"^revise:\s*", "", answer.strip(), flags=re.I)
            guidance.append(f"막혔던 사유: {blocked}\n사람의 답: {text_answer}")
            retry = prompt + "\n\n# 사람의 지시(막혔던 문제에 대한 답)\n" + "\n\n".join(guidance) + "\n위 지시를 따라 이 단계를 다시 수행한다."
            result = self._call(ctx, "work", retry, self._system(ctx), tools, schema)
            data = result.structured or {}
            cost, duration, turns, denials = cost + result.cost_usd, duration + result.duration_ms, turns + result.turns, denials + list(result.denials)
            blocked = str(data.get("blocked") or "").strip()
        text = str(data.get("summary") or result.text).strip()
        if ask_next and role == "review":  # 수정 요청(이미 지나온 stage 로 되돌아감)이 상한에 닿으면 멈춘다(D58)
            picked = data.get("next")
            order = [s.stage for s in ctx.history]
            first_review = order.index(ctx.name) if ctx.name in order else len(order)
            upstream = {s for s in order[:first_review]}  # 처음 리뷰하기 전에 지나온 stage 로 돌아가는 것이 수정 요청이다(앞으로 가는 verify 등은 아니다)
            rejected = sum(1 for s in ctx.history if s.stage == ctx.name and s.chosen in upstream)
            if isinstance(picked, str) and picked in upstream:
                rejected += 1
                if rejected >= self.max_review_rounds:
                    raise ExecutionStop("review-limit", f"리뷰가 수정 요청을 {rejected}번 해서 멈췄습니다(상한 {self.max_review_rounds}). 같은 지적이 반복되면 요청이나 환경을 사람이 확인해야 합니다. 마지막 리뷰:\n{text}")
        decisions = [str(d).strip() for d in (data.get("decisions") or []) if str(d).strip()] if conditional else []
        # 에이전트가 요청을 혼자 해석했다고 보고하면 조건 게이트를 모두 연다: 사람이 그 해석을 보고 승인하거나 고치게 한다(N7, D56).
        opened = [*always, *[g for g in conditional if decisions or g in data.get("openGates", [])]]
        self._decisions = decisions
        self._bump = data.get("bump") if data.get("bump") in BUMPS else None
        return StageOutcome(
            summary=text,
            next=data.get("next") if ask_next else None,
            open_gates=opened,
            meta={"costUsd": cost, "durationMs": duration, "turns": turns, "denials": denials,
                  **({"decisions": decisions} if decisions else {}),
                  **({"bump": data["bump"]} if data.get("bump") in BUMPS else {}),
                  **({"replayed": True} if self._was_replay else {})},
        )

    def _tool_stage(self, ctx: StageContext, role: str) -> StageOutcome:
        """에이전트 없이 sglab 이 실행하는 stage. 결과는 기록하고, 이어하기에서는 다시 실행하지 않고 재생한다(릴리즈를 두 번 하지 않는다)."""
        event = self._next_event("work", ctx)
        replayed = event is not None
        if replayed:
            data = event["result"].structured or {}
            self.say(f"↺ {ctx.name} ({ctx.worker}) {role}  이전 실행 결과 재사용")
        else:
            self.say(f"▶ {ctx.name} ({ctx.worker}) {role} …")
            started = time.monotonic()
            data = self._run_tool(ctx, role)
            self.say(f"  ✓ {ctx.name} {role}  {time.monotonic() - started:.1f}s")
            self._log(ctx, "work", {"tool": role, "structured": data, "text": data["summary"], "costUsd": 0.0, "durationMs": 0, "turns": 0, "denials": []})
        if role == "verify" and not data["data"]["passed"]:
            failed = 1 + sum(1 for s in ctx.history if s.run and s.run.get("tool") == "verify" and not (s.run.get("data") or {}).get("passed", True))
            if failed >= self.max_verify_failures:
                raise ExecutionStop("verify-failed", f"verify 가 {failed}번 실패해 멈췄습니다(상한 {self.max_verify_failures}). 마지막 결과:\n{data['summary']}")
        nxt = None
        if role == "verify" and len(ctx.edges) >= 2:  # 첫 번째 전이는 통과, 두 번째는 실패(D37)
            nxt = ctx.edges[0]["stage"] if data["data"]["passed"] else ctx.edges[1]["stage"]
        return StageOutcome(summary=data["summary"], next=nxt, meta={
            "costUsd": 0.0, "durationMs": 0, "turns": 0, "denials": [], "tool": role, "data": data["data"], **({"replayed": True} if replayed else {}),
        })

    def _run_tool(self, ctx: StageContext, role: str) -> dict:
        wd = self.config.workdir
        if role == "verify":
            res = self.verify_fn(wd) if self.verify_fn else run_verify(wd, **({"checks_since": self.checks_since} if self.checks_since is not None else {}))
            return {"summary": res.summary, "data": res.to_dict()}
        notes = self._release_notes(ctx)
        try:
            rel = (self.release_fn or make_release)(wd, self.log_dir.name if self.log_dir else "run", self.request, notes,
                                                    (self.log_dir or wd.parent) / "release", bump=self._release_bump(ctx))
        except Exception as err:  # noqa: BLE001 - 릴리즈 실패(git 없음 등)는 실행을 멈추고 사유를 남긴다
            raise ExecutionStop("agent-error", f"stage '{ctx.name}' 릴리즈에 실패했습니다: {err}") from err
        return {"summary": f"릴리즈 {rel['version']} 완료. 커밋 {str(rel['commit'])[:8]}, 아카이브 {rel['archive']}", "data": rel}

    def _release_bump(self, ctx: StageContext) -> str:
        """버전 올림: 게이트 응답의 `approved patch|minor` 가 우선, 없으면 release_approval 의 제안, 없으면 minor(D60)."""
        for step in reversed(ctx.history):
            if step.stage != RELEASE_APPROVAL:
                continue
            answer = str(next(iter((step.gates or {}).values()), "") or "")
            m = re.match(r"\s*approved\b[\s:,-]*(patch|minor)\b", answer, re.I)
            if m:
                return m.group(1).lower()
            proposed = (step.run or {}).get("bump")
            return proposed if proposed in BUMPS else "minor"
        return "minor"

    def _release_notes(self, ctx: StageContext) -> str:
        """변경 이력에 들어갈 릴리즈 노트: 릴리즈 승인 요약 + 스펙·구현·검토·점검 결과 + 점검 경고(회귀 검사 등)(D60)."""
        head = self._last_summary(ctx, RELEASE_APPROVAL) or self._last_summary(ctx, "implement") or self.request
        lines = [_clip(head, _NOTE_HEAD_MAX)]

        def add(label: str, text: str) -> None:
            text = " ".join(text.split())
            if text:
                lines.append(f"- {label}: {_clip(text, _NOTE_SECTION_MAX)}")
        add("스펙", self._last_summary(ctx, "spec"))
        add("구현", self._last_summary(ctx, "implement"))
        add("검토", self._last_summary(ctx, "review"))
        for step in reversed(ctx.history):
            if step.run and step.run.get("tool") == "verify":
                checks = (step.run.get("data") or {}).get("checks") or []
                add("점검", ", ".join(f"{c['name']} {'통과' if c['ok'] else '실패'}" for c in checks if c.get("ok") or c.get("blocking")))
                for c in checks:
                    if not c.get("ok") and not c.get("blocking"):
                        add("경고", f"{c['name']} ({c.get('detail', '')})" if c.get("detail") else str(c["name"]))
                break
        return "\n".join(lines)

    def _last_summary(self, ctx: StageContext, stage: str) -> str:
        for step in reversed(ctx.history):
            if step.stage == stage and step.run:
                return str(step.run.get("summary", ""))
        return ""

    def unused_gate_answers(self) -> dict[str, list[str]]:
        """쓰이지 않은 사전 지정 응답(게이트 이름 오타를 알아채기 위해)."""
        return {k: v for k, v in self._preset.items() if v}

    def gate(self, ctx: StageContext, name: str, gate: dict) -> str:
        decisions = list(self._decisions) if ctx.stage.get("gates") else []
        self.say(f"\n[게이트 {name}] stage '{ctx.name}': {gate.get('prompt', '')}\n  기대하는 응답: {gate.get('outputs', '')}")
        if self._bump and ctx.name == RELEASE_APPROVAL:
            self.say(f"  제안된 버전 올림: {self._bump}  (바꾸려면 'approved patch' 또는 'approved minor' 로 응답)")
        if decisions:
            self.say("  ⚠ 사람이 확인할 해석(요청의 충돌·모호함을 에이전트가 정한 것):\n" + "\n".join(f"   - {d}" for d in decisions))
        event = self._next_event("gate", ctx, name)
        if event is not None:
            self.say(f"  (이전 실행의 응답) {event['answer']}")
            return event["answer"]
        if self._preset.get(name):
            answer = self._preset[name].pop(0)
            self.say(f"  (미리 지정한 응답) {answer}")
            if decisions:
                self.say(f"  ⚠ 에이전트의 해석 {len(decisions)}건이 검토 없이 승인됐다(SPEC 의 '해석(결정)' 을 확인하세요)")
            self._log(ctx, "gate", {"gate": name, "answer": answer, "source": "preset"})
            return answer
        for _ in range(_GATE_RETRIES):
            try:
                answer = self.ask("응답> ")
            except EOFError:
                break
            if answer.strip():
                self._log(ctx, "gate", {"gate": name, "answer": answer.strip(), "source": "human"})
                return answer.strip()
        self.pending_gate = {"gate": name, "stage": ctx.name, "prompt": str(gate.get("prompt", "")), "outputs": str(gate.get("outputs", "")),
                             **({"decisions": decisions} if decisions else {})}
        raise ExecutionStop("gate-pending", f"게이트 '{name}'(stage '{ctx.name}')에 응답이 없어 멈췄습니다.")

    def decide(self, ctx: StageContext) -> str:
        candidates = [e["stage"] for e in ctx.edges]
        if len(candidates) == 1:
            return candidates[0]  # 고를 것이 없다
        schema = {
            "type": "object",
            "properties": {"next": {"type": "string", "enum": candidates}, "reason": {"type": "string"}},
            "required": ["next", "reason"],
        }
        edges = "\n".join(f"- {e['stage']}: {e['when'] or '(조건 없음)'}" for e in ctx.edges)
        prompt = (
            f"# 요청\n{self.request}\n\n# 진행 기록\n{self._history(ctx, include_current=True)}\n\n"
            f"# 판단할 것\n'{ctx.name}' 다음에 어느 stage 로 갈지 고른다. 후보와 조건(자연어):\n{edges}\n\n"
            "진행 기록(특히 게이트 응답과 마지막 요약)을 근거로 조건에 맞는 후보 하나를 next 에 고르고 reason 에 한 줄로 근거를 적는다."
        )
        result = self._call(ctx, "decide", prompt, "당신은 workflow 의 다음 단계를 고르는 판단자다. 도구는 필요한 만큼만 읽기로 쓴다.",
                            READ_TOOLS, schema, permission_mode="plan")
        picked = (result.structured or {}).get("next")
        if not isinstance(picked, str):
            raise ExecutionStop("agent-error", f"stage '{ctx.name}' 의 다음 단계 판단 응답에 next 가 없습니다.")
        return picked

    # ---- 프롬프트 ----
    def _system(self, ctx: StageContext) -> str:
        body = self.workers.get(ctx.worker, {}).get("body", "").strip()
        skills = [text.strip() for _, text, owner in self.skills if owner in (None, ctx.worker) and text.strip()]
        parts = [body] if body else []
        parts.append(
            "# 작업 규칙\n"
            "- 작업 폴더(현재 폴더)에서만 일한다. 폴더 밖 파일은 읽거나 쓸 수 없다.\n"
            "- 허용되지 않은 도구 호출은 자동으로 거부된다. 거부되면 우회하지 말고 summary 에 적는다.\n"
            "- 응답은 지정한 JSON 스키마로만 한다. summary 에는 다음 단계가 알아야 할 모든 것"
            "(결정, 바꾼 파일, 테스트 결과)을 적는다. 다음 단계는 이 요약만 볼 수 있다."
        )
        tools = tools_for_role(self.workers.get(ctx.worker, {}).get("role"))
        if "Bash" in tools:
            allowed = ", ".join(f"`{p[len('Bash('):-1].replace('*', '').strip()}`" for p in bash_allow_for(self.config, tools))
            editable = "Edit" in tools or "Write" in tools
            parts.append(
                "# 셸 사용 규칙\n"
                f"- 셸은 다음 명령으로 시작하는 **한 줄짜리 단일 명령**만 실행된다: {allowed}. 테스트는 `uv run pytest -q` 로 실행한다.\n"
                "- `cd`, `&&`, `;`, 파이프(`|`), `python -m ...`, `ls`, `cat` 같은 다른 명령은 모두 거부된다. 이미 작업 폴더에서 실행 중이므로 `cd` 는 필요 없다.\n"
                + ("- 파일은 Read/Grep/Glob/Edit/Write 도구로 다룬다. " if editable
                   else "- 파일은 Read/Grep/Glob 도구로 읽는다. 이 역할은 코드나 테스트를 고치지 않는다. 셸은 테스트를 실행해 결과를 확인하는 데만 쓴다. ")
                + "거부되면 같은 시도를 반복하지 말고 허용된 명령으로 바꾼다. "
                "`uv run pytest` 를 실행해 보지도 않고 \"셸이 막혔다\"고 보고하지 않는다."
            )
        if skills:
            parts.append("# 스킬\n" + "\n\n".join(skills))
        return "\n\n".join(parts)

    def _stage_prompt(self, stage: dict) -> str:
        prompt = stage.get("prompt")
        if isinstance(prompt, dict) and isinstance(prompt.get("file"), str):
            path = self.factory_root / Path(*prompt["file"].replace("\\", "/").split("/"))
            return path.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
        return str(prompt or "").strip()

    def _history(self, ctx: StageContext, *, include_current: bool = False) -> str:
        lines = []
        for s in ctx.history:
            if (s is ctx.step and not include_current) or s.run is None:
                continue
            gates = "".join(f"\n  게이트 {k}: {v}" for k, v in s.gates.items())
            lines.append(f"- {s.stage} ({s.worker}): {s.run.get('summary', '')}{gates}")
        return "\n".join(lines) or "(아직 없음. 첫 단계)"

    def _work_prompt(self, ctx: StageContext, gates: dict, always: list[str], conditional: list[str], ask_next: bool) -> str:
        parts = [
            f"# 요청\n{self.request}",
            f"# 지금까지의 진행\n{self._history(ctx)}",
            f"# 현재 단계: {ctx.name} (담당: {ctx.worker})\n{self._stage_prompt(ctx.stage)}",
        ]
        if ctx.stage.get("inputs"):
            parts.append(f"입력: {ctx.stage['inputs']}")
        if ctx.stage.get("outputs"):
            parts.append(f"기대 산출: {ctx.stage['outputs']}")
        if gates:
            lines = [f"- {g}: 항상 열린다(사람이 응답한다)." for g in always]
            lines += [f"- {g}: 열리는 조건: {as_dict(gates[g]).get('when')}. 해당하면 openGates 에 넣는다." for g in conditional]
            parts.append("# 게이트(사람 승인)\n" + "\n".join(lines))
            if conditional:
                parts.append("# 요청 해석 보고\n요청에 서로 충돌하거나 모호한 부분이 있어 네가 해석을 정해야 했다면 decisions 에 **한 줄씩** 적는다"
                             "(무엇이 충돌·모호했고 어떻게 풀었는지). 없으면 빈 배열이다. decisions 가 비어 있지 않으면 사람 확인 게이트가 열려 "
                             "사람이 그 해석을 보고 승인하거나 고친다. 사람 몰래 해석을 정하지 않는다.")
        if ask_next:
            edges = "\n".join(f"- {e['stage']}: {e['when']}" for e in ctx.edges)
            parts.append(f"# 다음 단계 후보\n{edges}\n작업 결과에 맞는 후보 하나를 next 에 고른다.")
        return "\n\n".join(parts)

    # ---- 호출·기록 ----
    def _call(self, ctx: StageContext, kind: str, prompt: str, system: str, tools: tuple[str, ...], schema: dict,
              permission_mode: str | None = None) -> AgentResult:
        self.calls += 1
        self._was_replay = False
        event = self._next_event(kind, ctx)
        if event is not None:  # 이전 실행에서 끝난 호출: 에이전트를 다시 부르지 않고 기록한 결과를 쓴다
            result = event["result"]
            self._was_replay = True
            self.replayed += 1
            self.total_cost += result.cost_usd
            self.replayed_cost += result.cost_usd
            self._tally(result)
            self.say(f"↺ {ctx.name} ({ctx.worker or '-'}) {kind}  이전 실행 결과 재사용  ${result.cost_usd:.4f}")
            return result
        started = time.monotonic()
        attempts = self.retries + 1
        for attempt in range(1, attempts + 1):
            self._check_cost(ctx)
            self.say(f"▶ {ctx.name} ({ctx.worker or '-'}) {kind} …" + (f"  (재시도 {attempt - 1}/{self.retries})" if attempt > 1 else ""))
            try:
                result = self.agent(self.config, prompt, tools=tools, schema=schema, system_prompt=system, permission_mode=permission_mode)
                break
            except AgentError as err:
                self._record_failure(err.cost_usd, err.usage)
                self._log(ctx, kind, {"prompt": prompt, "systemPrompt": system, "tools": list(tools), "error": str(err), "status": err.status,
                                      "costUsd": err.cost_usd, "costKnown": err.cost_usd is not None, "partialUsage": err.usage,
                                      "durationMs": int((time.monotonic() - started) * 1000)})
                if attempt < attempts and err.status in RETRYABLE:  # 일시적일 수 있는 실패만 다시 시도한다(실패 기록은 남는다)
                    self.say(f"  ⚠ {err.status}: {err}  → 잠시 뒤 다시 시도합니다")
                    self.sleep(min(30, 2 * attempt))
                    continue
                raise ExecutionStop(err.status, f"stage '{ctx.name}': {err}") from err
        self.total_cost += result.cost_usd
        self._tally(result)
        self._log(ctx, kind, {
            "prompt": prompt, "systemPrompt": system, "tools": list(tools), "structured": result.structured, "text": result.text,
            "costUsd": result.cost_usd, "durationMs": result.duration_ms, "turns": result.turns, "denials": result.denials,
            "usage": result.usage, "models": result.models, "costBasis": result.cost_basis,
            "stopReason": result.stop_reason, "trace": result.trace, "listCostUsd": result.list_cost_usd,
            "backend": self.config.backend, "profile": self.config.profile,
        })
        denied = f"  (거부된 도구 호출 {len(result.denials)}건)" if result.denials else ""
        self.say(f"  ✓ {ctx.name} {kind}  {time.monotonic() - started:.1f}s  ${result.cost_usd:.4f}{denied}")
        return result

    def _tally(self, result: AgentResult) -> None:
        for k, v in result.usage.items():
            self.usage_total[k] = self.usage_total.get(k, 0) + int(v or 0)
        if result.usage or result.models:
            self.cost_bases.add(result.cost_basis)

    def _check_cost(self, ctx: StageContext) -> None:
        """새 호출을 시작하기 전에 누적 비용이 상한에 닿았으면 멈춘다(이어하기로 재사용한 비용도 센다). 넘는 폭은 호출 한 번 이내."""
        if self.max_cost is None:
            return
        est = self._unknown_estimate()  # 비용을 모르는 실패 호출은 평균 비용으로 어림해 한도 판단에만 쓴다(D59)
        if self.total_cost + est >= self.max_cost:
            over = self.total_cost - self.max_cost
            note = f" 비용을 알 수 없는 실패 호출 {self.failed_unknown}건은 추정 ${est:.4f} 로 셌습니다." if est else ""
            over_txt = f" 상한을 ${over:.4f} 넘겼습니다(상한은 호출 전에만 확인하므로 호출 한 번분까지 넘을 수 있습니다)." if over > 0 else ""
            raise ExecutionStop("cost-limit", f"누적 비용 ${self.total_cost:.4f} 이(가) 상한 ${self.max_cost:g} 에 닿아 stage '{ctx.name}' 전에 멈췄습니다.{over_txt}{note} "
                                              "상한을 올려 --resume 으로 이어할 수 있습니다.")

    def _next_event(self, kind: str, ctx: StageContext, gate: str | None = None) -> dict | None:
        """재생할 이전 기록의 다음 항목. 기록이 끝났으면 None(이후는 실제로 실행). 어긋나면 멈춘다."""
        if not self._events:
            return None
        head = self._events[0]
        if head["kind"] != kind or head["stage"] != ctx.name or (gate is not None and head.get("gate") != gate):
            want = f"{kind} '{ctx.name}'" + (f" 게이트 '{gate}'" if gate else "")
            got = f"{head['kind']} '{head['stage']}'" + (f" 게이트 '{head['gate']}'" if head["kind"] == "gate" else "")
            raise ExecutionStop(
                "resume-mismatch",
                f"기록의 다음 항목은 {got} 인데 지금 경로는 {want} 입니다. 팩토리 정의가 바뀌었거나 기록 파일이 지워졌을 수 있어 이어갈 수 없습니다.",
            )
        return self._events.pop(0)

    def _log(self, ctx: StageContext, kind: str, payload: dict) -> None:
        if self.log_dir is None:
            return
        self._seq += 1
        n = self._seq
        self.log_dir.mkdir(parents=True, exist_ok=True)
        data = {"schemaVersion": RECORD_SCHEMA_VERSION, "stage": ctx.name, "worker": ctx.worker, "kind": kind, **payload}
        (self.log_dir / f"{n:02d}-{ctx.name}-{kind}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n"
        )
