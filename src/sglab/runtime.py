"""미니 런타임: 시나리오에 따라 blueprint 를 따라가 보는 시뮬레이터. (docs/decisions.md D19~D22)

**에이전트를 실행하지 않는다.** 각 stage 에서 일어나는 일은 방문 기록뿐이며 worker 는 이름만 남긴다.
OFS 스펙은 전이 선택(`when` 은 자연어)과 게이트 응답의 처리를 정하지 않으므로,
분기는 시나리오 파일이 미리 정해 준 선택을 **순서대로** 소비해서 결정하고, 비어 있는 부분은
`policy`(first/last/loop)가 대신 고를 수 있다(D24). `loop` 는 순환이 끝나지 않는 경우를 시험한다.

범위: 인라인 중첩 scope 를 지원한다(D23). 공유 blueprint(`extends`)는 내려받지 않으므로
만나면 `unsupported` 로 멈춘다(조용히 틀리게 돌지 않는다).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .context import as_dict, as_list
from .diagnostics import OfsParseError
from .parse import parse_yaml_mapping
from .validate import validate_factory

END = "end"
START = "start"
DEFAULT_MAX_STEPS = 50
POLICIES = ("first", "last", "loop")  # 시나리오가 정하지 않은 분기를 대신 고르는 정책(D24)

# 종료 상태: completed | stuck | invalid-choice | step-limit | unsupported
Status = str


class ScenarioError(Exception):
    """시뮬레이션을 시작할 수 없는 입력 오류(시나리오 형식, 팩토리 검증 오류)."""


@dataclass
class Scenario:
    """분기와 게이트 응답을 미리 정해 둔 입력.

    transitions: stage 이름(또는 `start`) -> 그 stage 를 떠날 때마다 순서대로 소비할 대상 목록.
    gates: 게이트 이름 -> 방문할 때마다 순서대로 소비할 응답 목록.
    policy: 시나리오에 고를 항목이 없을 때 쓰는 정책. None 이면 `stuck` 으로 멈춘다(엄격 모드).
        first=항상 첫 후보, last=항상 마지막 후보, loop=이미 방문한 stage 로 되돌아가는 간선을 우선(순환 시험).
    """

    transitions: dict[str, list[str]] = field(default_factory=dict)
    gates: dict[str, list[str]] = field(default_factory=dict)
    max_steps: int = DEFAULT_MAX_STEPS
    policy: str | None = None

    def __post_init__(self) -> None:
        if self.policy is not None and self.policy not in POLICIES:
            raise ScenarioError(f"policy 는 {', '.join(POLICIES)} 중 하나여야 합니다(현재: {self.policy!r}).")

    @classmethod
    def load(cls, path: str | Path) -> Scenario:
        try:
            data = parse_yaml_mapping(Path(path).read_text(encoding="utf-8"))
        except (OSError, OfsParseError) as err:
            raise ScenarioError(f"시나리오를 읽지 못했습니다: {err}") from err
        unknown = set(data) - {"transitions", "gates", "maxSteps", "policy"}
        if unknown:
            raise ScenarioError(f"알 수 없는 시나리오 키: {', '.join(sorted(unknown))}")
        max_steps = data.get("maxSteps", DEFAULT_MAX_STEPS)
        if not isinstance(max_steps, int) or isinstance(max_steps, bool) or max_steps < 1:
            raise ScenarioError("maxSteps 는 1 이상의 정수여야 합니다.")
        return cls(
            transitions=_string_lists(data.get("transitions"), "transitions"),
            gates=_string_lists(data.get("gates"), "gates"),
            max_steps=max_steps,
            policy=data.get("policy"),
        )


def _string_lists(value: Any, name: str) -> dict[str, list[str]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ScenarioError(f"{name} 는 매핑이어야 합니다.")
    out: dict[str, list[str]] = {}
    for key, items in value.items():
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            raise ScenarioError(f"{name}.{key} 는 문자열 목록이어야 합니다.")
        out[key] = list(items)
    return out


@dataclass
class Step:
    stage: str
    worker: str
    gates: dict[str, str] = field(default_factory=dict)  # 이 방문에서 받은 게이트 응답
    chosen: str | None = None  # 이 stage 를 떠나며 고른 대상(end 포함)
    scope: tuple[str, ...] = ()  # 이 stage 를 감싼 중첩 scope stage 들(바깥부터). 루트면 빈 튜플
    is_scope: bool = False  # 안쪽 stages 를 가진 중첩 scope stage 인가
    run: dict | None = None  # 에이전트를 실제로 실행했을 때만: summary, costUsd, durationMs, turns, denials (D26)

    def to_dict(self) -> dict[str, Any]:
        """`simulate --format json` 의 한 단계. 키 이름은 공개 계약이다(docs/usage.md)."""
        out: dict[str, Any] = {
            "stage": self.stage,
            "worker": self.worker,
            "scope": list(self.scope),
            "isScope": self.is_scope,
            "gates": dict(self.gates),
            "chosen": self.chosen,
        }
        if self.run is not None:  # 시뮬레이션 출력은 이 키가 없다(기존 계약 유지)
            out["run"] = self.run
        return out


@dataclass
class Trace:
    status: Status = "completed"
    message: str = ""
    steps: list[Step] = field(default_factory=list)
    meta: dict = field(default_factory=dict)  # 에이전트 실행 요약(totalCostUsd, agentCalls). 시뮬레이션이면 비어 있다

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"status": self.status, "message": self.message, "steps": [s.to_dict() for s in self.steps]}
        if self.meta:
            out["run"] = dict(self.meta)
        return out

    def format(self) -> str:
        lines = []
        for i, s in enumerate(self.steps, 1):
            gates = "".join(f"  [gate {k}={v}]" for k, v in s.gates.items())
            marker = " [scope]" if s.is_scope else ""
            lines.append(f"{i:>3}. {'  ' * len(s.scope)}{s.stage} ({s.worker}){marker}{gates}  -> {s.chosen or '?'}")
        tail = f"상태: {self.status}" + (f" — {self.message}" if self.message else "")
        if self.meta:
            tail += f"\n에이전트 호출 {self.meta.get('agentCalls', 0)}회, 총 비용 ${self.meta.get('totalCostUsd', 0):.4f}"
            if self.meta.get("replayedCalls"):
                tail += f" (이어하기: 이전 결과 {self.meta['replayedCalls']}회 재사용, 이번 실행 비용 ${self.meta.get('newCostUsd', 0):.4f})"
            fc = self.meta.get("failedCalls")
            if fc:  # 실패한 호출도 비용을 쓴다(D59): 알 수 있는 금액은 총 비용에 이미 들어 있고, 모르는 호출은 추정치를 따로 보인다
                tail += f"\n실패한 호출 {fc['count']}회(알려진 비용 ${fc['knownCostUsd']:.4f}은 총 비용에 포함"
                if fc.get("unknownCostCalls"):
                    tail += f", 비용을 알 수 없는 {fc['unknownCostCalls']}회는 추정 ${fc.get('estimatedUnknownCostUsd', 0):.4f} 이며 총 비용에 불포함"
                tail += ")"
            if self.meta.get("overshootUsd"):
                tail += f"\n비용 상한을 ${self.meta['overshootUsd']:.4f} 넘겼습니다(상한은 호출 전에만 확인합니다)."
        return "\n".join([*lines, tail])


def _candidates(to: Any) -> list[str]:
    if isinstance(to, str):
        return [to]
    names = [e["stage"] for e in as_list(to) if isinstance(e, dict) and isinstance(e.get("stage"), str)]
    return list(dict.fromkeys(names))  # 중복 제거, 순서 유지


@dataclass
class StageContext:
    """실행기에게 넘기는 현재 지점의 정보."""

    name: str  # stage 이름. 시작점 판단이면 "start"
    worker: str
    stage: dict
    scope: tuple[str, ...]
    edges: list[dict]  # [{"stage", "when"}]. `to` 가 문자열이면 한 개(when 은 빈 문자열)
    history: list[Step]  # 지금까지의 방문(현재 stage 포함)
    step: Step | None  # 현재 방문 기록. 시작점 판단이면 None


@dataclass
class StageOutcome:
    summary: str
    next: str | None = None  # 에이전트가 같은 호출에서 고른 다음 stage(게이트가 없고 `to` 가 목록일 때)
    open_gates: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)  # costUsd, durationMs, turns, denials


class ExecutionStop(Exception):
    """실행기가 시뮬레이션을 끝내야 할 때 낸다(에이전트 실패, 타임아웃, 게이트 응답 없음 등)."""

    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


class Executor(Protocol):
    """에이전트를 실제로 실행하는 쪽(executor.py). simulate 에 주면 분기를 시나리오 대신 에이전트·사람이 정한다."""

    def run_stage(self, ctx: StageContext) -> StageOutcome: ...

    def gate(self, ctx: StageContext, name: str, gate: dict) -> str: ...

    def decide(self, ctx: StageContext) -> str: ...

    def summary(self) -> dict: ...


class _Stop(Exception):
    """시뮬레이션을 끝내는 비정상 종료(내부용)."""

    def __init__(self, status: Status, message: str):
        super().__init__(message)
        self.status = status


class _Cursor:
    """시나리오의 선택 목록을 순서대로 소비한다."""

    def __init__(self, scenario: Scenario):
        self._transitions = {k: list(v) for k, v in scenario.transitions.items()}
        self._gates = {k: list(v) for k, v in scenario.gates.items()}
        self._policy = scenario.policy
        self._seen: set[str] = set()  # 지금까지 고른 대상(loop 정책이 "되돌아가기"를 가리는 데 쓴다)

    def choose(self, key: str, to: Any) -> str:
        """문자열 `to` 는 무조건 전이, 목록은 시나리오가 고르고, 비어 있으면 정책이 고른다."""
        picked = to if isinstance(to, str) else self._pick(key, _candidates(to))
        self._seen.add(picked)
        return picked

    def _pick(self, key: str, candidates: list[str]) -> str:
        queue = self._transitions.get(key)
        if queue:
            picked = queue.pop(0)
            if picked not in candidates:
                raise _Stop("invalid-choice", f"'{key}' 의 선택 '{picked}' 은(는) 후보({', '.join(candidates)})에 없습니다.")
            return picked
        if self._policy is None:
            raise _Stop("stuck", f"'{key}' 에서 다음 stage 를 고를 시나리오 항목이 없습니다(후보: {', '.join(candidates)}).")
        if self._policy == "first":
            return candidates[0]
        if self._policy == "last":
            return candidates[-1]
        # loop: 이미 방문한 stage 로 되돌아가는 간선 > 아직 안 가 본 비-end 후보 > 첫 후보
        back = [c for c in candidates if c in self._seen and c != END]
        forward = [c for c in candidates if c != END]
        return (back or forward or candidates)[0]

    def gate_response(self, name: str) -> str | None:
        queue = self._gates.get(name)
        return queue.pop(0) if queue else None


def _repeat_summary(trace: Trace) -> str:
    """상한에 닿았을 때 어느 stage 가 반복됐는지 요약한다."""
    counts = Counter(s.stage for s in trace.steps)
    repeated = [f"{name}×{n}" for name, n in counts.most_common(3) if n >= 2]
    return f"반복된 stage: {', '.join(repeated)}." if repeated else ""


def load_blueprint(root: str | Path) -> dict:
    """팩토리를 검증하고 통과하면 blueprint 를 돌려준다. simulate 와 explore 가 함께 쓴다.

    검증 오류가 있는 팩토리는 거부한다(그래프가 깨진 채 따라가면 결과를 믿을 수 없다).
    """
    result = validate_factory(root)
    if not result.ok:
        raise ScenarioError(
            f"팩토리에 검증 오류 {result.count('error')}건이 있어 실행하지 않습니다. 먼저 `sglab validate` 로 고치세요."
        )
    factory = result.tree.factory
    return as_dict(as_dict(factory.data if factory else {}).get("blueprint"))


def simulate(root: str | Path, scenario: Scenario, executor: Executor | None = None) -> Trace:
    """`root` 팩토리의 blueprint 를 따라간다. 분기는 시나리오·정책이 정하고, `executor` 를 주면 에이전트가 실제로 실행된다(D26)."""
    blueprint = load_blueprint(root)
    trace = Trace()
    try:
        _walk(blueprint, scenario, trace, executor)
    except _Stop as stop:
        trace.status, trace.message = stop.status, str(stop)
    if executor is not None:
        trace.meta = executor.summary()
    return trace


def _walk(blueprint: dict, scenario: Scenario, trace: Trace, executor: Executor | None = None) -> None:
    if "extends" in blueprint:
        raise _Stop("unsupported", "공유 blueprint(extends)는 지원하지 않습니다.")
    _run_scope(blueprint, START, (), _Cursor(scenario), scenario, trace, executor)


def _edges(to: Any) -> list[dict]:
    if isinstance(to, str):
        return [{"stage": to, "when": ""}]
    return [{"stage": e["stage"], "when": str(e.get("when", ""))} for e in as_list(to) if isinstance(e, dict) and isinstance(e.get("stage"), str)]


def _decide(executor: Executor, ctx: StageContext) -> str:
    """에이전트가 고른 대상. 후보 밖이면 invalid-choice 로 멈춘다."""
    try:
        picked = executor.decide(ctx)
    except ExecutionStop as stop:
        raise _Stop(stop.status, str(stop)) from stop
    allowed = [e["stage"] for e in ctx.edges]
    if picked not in allowed:
        raise _Stop("invalid-choice", f"'{ctx.name}' 의 선택 '{picked}' 은(는) 후보({', '.join(allowed)})에 없습니다.")
    return picked


def _run_scope(
    scope: dict, start_key: str, path: tuple[str, ...], cursor: _Cursor, scenario: Scenario, trace: Trace,
    executor: Executor | None = None,
) -> None:
    """scope 하나를 `start` 에서 `end` 까지 따라간다. 중첩 scope stage 를 만나면 재귀로 들어간다.

    `end` 는 **그 scope 만** 끝낸다. 중첩 scope 가 끝나면 호출한 쪽이 그 stage 의 `to` 를 이어서 따른다(D23).
    """
    stages = as_dict(scope.get("stages"))
    start_to = as_dict(scope.get("start")).get("to")
    if executor is not None and not isinstance(start_to, str):
        ctx = StageContext(start_key, "", scope, path, _edges(start_to), trace.steps, None)
        current = _decide(executor, ctx)
    else:
        current = cursor.choose(start_key, start_to)
    while current != END:
        if len(trace.steps) >= scenario.max_steps:
            raise _Stop("step-limit", f"{scenario.max_steps}단계를 넘어서 멈췄습니다(순환이 끝나지 않음). {_repeat_summary(trace)}")
        stage = as_dict(stages.get(current))
        if "extends" in stage:
            raise _Stop("unsupported", f"stage '{current}' 은(는) 공유 blueprint(extends)라서 지원하지 않습니다.")

        step = Step(stage=current, worker=str(stage.get("worker", "")), scope=path, is_scope="stages" in stage)
        trace.steps.append(step)
        ctx = StageContext(current, step.worker, stage, path, _edges(stage.get("to")), trace.steps, step)

        outcome: StageOutcome | None = None
        if executor is not None and not step.is_scope:
            try:
                outcome = executor.run_stage(ctx)
                step.run = {"summary": outcome.summary, **outcome.meta}
                gates = as_dict(stage.get("gates"))
                for gate in outcome.open_gates:
                    step.gates[gate] = executor.gate(ctx, gate, as_dict(gates.get(gate)))
            except ExecutionStop as stop:
                raise _Stop(stop.status, str(stop)) from stop
        elif executor is None:
            for gate in as_dict(stage.get("gates")):
                response = cursor.gate_response(gate)
                if response is not None:
                    step.gates[gate] = response

        if step.is_scope:
            _run_scope(stage, f"{current}/{START}", (*path, current), cursor, scenario, trace, executor)

        to = stage.get("to")
        if executor is None:
            current = step.chosen = cursor.choose(current, to)
        elif isinstance(to, str):
            current = step.chosen = to
        elif outcome is not None and outcome.next is not None and not step.gates:
            allowed = [e["stage"] for e in ctx.edges]
            if outcome.next not in allowed:
                raise _Stop("invalid-choice", f"'{current}' 의 선택 '{outcome.next}' 은(는) 후보({', '.join(allowed)})에 없습니다.")
            current = step.chosen = outcome.next
        else:
            current = step.chosen = _decide(executor, ctx)
