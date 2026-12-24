"""Blueprint 그래프 검증. (SPEC §5.3)

검사하는 것(스펙의 MUST):
- 루트 scope 의 worker 는 foreman 이어야 한다.
- stage 이름은 blueprint 전체에서 유일하다(중첩 scope 포함).
- leaf stage 의 `prompt.file` 은 Factory 루트 안에 실제로 있는 파일이어야 한다.
- `start.to` 는 같은 scope 의 형제 stage 를 가리키고 `end` 는 불가. stage `to` 는 형제 또는 `end`.
- 모든 scope 에서 `end` 가 `start` 로부터 도달 가능해야 한다.
- 워커 포함 관계는 비순환이어야 하고, 루트 foreman 은 중첩 scope 안에 배치될 수 없다.

스펙에 없는 확장 검사(코드 접두 `bp.` + spec="ext"):
- 도달 가능하지만 `end` 로 갈 수 없는 stage(막다른 길)를 경고한다. (docs/decisions.md D18: 무한 루프 방지책 부재)
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from .context import Ctx, as_dict, as_list, classify_ref

END = "end"


@dataclass
class BlueprintInfo:
    present: bool = False
    complete: bool = True  # False: 공유 blueprint 를 해석하지 못해 stage 이름 목록이 불완전함
    stage_names: set[str] = field(default_factory=set)


def edge_targets(to: Any) -> list[str]:
    """`to` 는 문자열 하나(무조건 전이) 또는 {stage, when} 목록이다."""
    if isinstance(to, str):
        return [to]
    return [e["stage"] for e in as_list(to) if isinstance(e, dict) and isinstance(e.get("stage"), str)]


class _Walker:
    def __init__(self, ctx: Ctx, info: BlueprintInfo):
        self.ctx = ctx
        self.info = info
        self.file = ctx.factory_file
        self.names: dict[str, str] = {}  # stage 이름 -> 처음 선언된 위치
        self.containment: dict[str, set[str]] = defaultdict(set)
        self.root_worker: str | None = None
        self.foremen: set[str] = {
            n for n, r in ctx.workers.items() if r.data.get("workerRole") == "foreman"
        }

    def err(self, code: str, message: str, pointer: str, spec: str = "§5.3") -> None:
        self.ctx.error(code, message, self.file, pointer, spec)

    # ---- 루트 ----
    def run(self, blueprint: dict) -> None:
        worker = blueprint.get("worker")
        self.root_worker = worker if isinstance(worker, str) else None
        if self.root_worker:
            self.foremen.add(self.root_worker)
        self._check_root_worker(worker)
        self._walk_scope(blueprint, "/blueprint", nested=False)
        self._check_containment()

    def _check_root_worker(self, worker: Any) -> None:
        ptr = "/blueprint/worker"
        if not isinstance(worker, str):
            return
        self.ctx.check_worker(worker, self.file, ptr, "§5.3")
        kind = classify_ref(worker, self.ctx.import_aliases)
        if kind == "local" and worker in self.ctx.workers:
            if self.ctx.workers[worker].data.get("workerRole") != "foreman":
                self.err(
                    "bp.root-worker-not-foreman",
                    f"루트 scope 의 worker '{worker}' 는 foreman 이어야 합니다"
                    f"(workers/{worker}/worker.md 에 workerRole: foreman).",
                    ptr,
                )
        elif kind in ("warp", "import"):
            self.ctx.warning(
                "bp.root-worker-unverified",
                f"루트 worker '{worker}' 가 foreman 인지 공유 컴포넌트라 확인할 수 없습니다.",
                self.file,
                ptr,
                "§5.3",
            )

    # ---- scope 순회 ----
    def _walk_scope(self, scope: dict, pointer: str, nested: bool) -> None:
        scope_worker = scope.get("worker") if isinstance(scope.get("worker"), str) else None
        stages = as_dict(scope.get("stages"))
        siblings = list(stages)
        graph: dict[str, list[str]] = {}

        for name, raw in stages.items():
            stage = as_dict(raw)
            sp = f"{pointer}/stages/{name}"
            if name in self.names:
                self.err(
                    "bp.stage-name-duplicate",
                    f"stage 이름 '{name}' 이(가) blueprint 전체에서 중복됩니다(처음 선언: {self.names[name]}).",
                    sp,
                )
            else:
                self.names[name] = sp
            self.info.stage_names.add(name)
            graph[name] = edge_targets(stage.get("to"))

            if "extends" in stage:
                self.info.complete = False
                self.ctx.check_ref("blueprint", stage["extends"], set(), self.file, f"{sp}/extends", "§4.1")
                continue

            worker = stage.get("worker")
            self.ctx.check_worker(worker, self.file, f"{sp}/worker", "§5.3")

            if "stages" in stage:  # 인라인 중첩 scope
                if scope_worker and isinstance(worker, str):
                    self.containment[scope_worker].add(worker)
                if isinstance(worker, str) and worker in self.foremen:
                    self.err(
                        "bp.foreman-in-nested-scope",
                        f"루트 foreman '{worker}' 를 중첩 scope 에 배치할 수 없습니다.",
                        f"{sp}/worker",
                    )
                self._walk_scope(stage, sp, nested=True)
            else:
                if nested and isinstance(worker, str) and worker in self.foremen:
                    self.err(
                        "bp.foreman-in-nested-scope",
                        f"루트 foreman '{worker}' 를 중첩 scope 안의 stage 에 배치할 수 없습니다.",
                        f"{sp}/worker",
                    )
                self._check_prompt(stage.get("prompt"), f"{sp}/prompt")

        self._check_graph(scope, pointer, siblings, graph)

    def _check_prompt(self, prompt: Any, pointer: str) -> None:
        if not isinstance(prompt, dict) or not isinstance(prompt.get("file"), str):
            return
        rel = prompt["file"]
        ptr = f"{pointer}/file"
        pure = PurePosixPath(rel.replace("\\", "/"))
        if pure.is_absolute() or (len(rel) > 1 and rel[1] == ":") or ".." in pure.parts:
            self.err("bp.prompt-file-outside-root", f"prompt 파일 '{rel}' 은 Factory 루트 안의 상대 경로여야 합니다.", ptr)
            return
        root = self.ctx.tree.root.resolve()
        target = (root / Path(*pure.parts)).resolve()
        if not target.is_relative_to(root):
            self.err("bp.prompt-file-outside-root", f"prompt 파일 '{rel}' 이(가) Factory 루트 밖을 가리킵니다.", ptr)
        elif not target.is_file():
            self.err("bp.prompt-file-missing", f"prompt 파일 '{rel}' 이(가) 존재하지 않습니다.", ptr)

    # ---- 그래프 ----
    def _check_graph(self, scope: dict, pointer: str, siblings: list[str], graph: dict[str, list[str]]) -> None:
        sibling_set = set(siblings)
        start = as_dict(scope.get("start"))
        start_targets = edge_targets(start.get("to"))

        valid_start: list[str] = []
        for target in start_targets:
            if target == END:
                self.err("bp.start-to-end", "start.to 는 end 를 가리킬 수 없습니다.", f"{pointer}/start/to")
            elif target not in sibling_set:
                self.err("bp.edge-unknown-target", f"start.to 의 대상 '{target}' 이(가) 같은 scope 에 없습니다.", f"{pointer}/start/to")
            else:
                valid_start.append(target)

        for name, targets in graph.items():
            for target in targets:
                if target != END and target not in sibling_set:
                    self.err(
                        "bp.edge-unknown-target",
                        f"stage '{name}' 의 대상 '{target}' 이(가) 같은 scope 에 없습니다(형제 stage 또는 end 만 가능).",
                        f"{pointer}/stages/{name}/to",
                    )

        if not valid_start:
            return  # start 자체가 잘못됐다면 도달성 분석은 의미가 없다

        reachable = self._bfs(valid_start, graph, sibling_set)
        if not any(END in graph[n] for n in reachable):
            self.err(
                "bp.end-unreachable",
                "이 scope 에서 start 로부터 end 에 도달할 수 없습니다(모든 scope 에서 도달 가능해야 함).",
                pointer,
            )
        for name in siblings:
            if name not in reachable:
                self.ctx.info(
                    "bp.stage-disconnected",
                    f"stage '{name}' 은(는) start 에서 도달할 수 없습니다. 스펙은 허용하지만 "
                    "automation 의 stage 지정이나 benchmark 로만 진입할 수 있습니다.",
                    self.file,
                    f"{pointer}/stages/{name}",
                    "§5.3",
                )
        can_finish = self._reverse_bfs(graph, sibling_set)
        for name in siblings:
            if name in reachable and name not in can_finish:
                self.ctx.warning(
                    "bp.stage-dead-end",
                    f"stage '{name}' 에서는 end 로 갈 수 없습니다(순환에 갇힘). 스펙 밖 확장 검사입니다.",
                    self.file,
                    f"{pointer}/stages/{name}",
                    "ext",
                )

    @staticmethod
    def _bfs(starts: list[str], graph: dict[str, list[str]], nodes: set[str]) -> set[str]:
        seen, queue = set(starts), deque(starts)
        while queue:
            for target in graph.get(queue.popleft(), []):
                if target in nodes and target not in seen:
                    seen.add(target)
                    queue.append(target)
        return seen

    @staticmethod
    def _reverse_bfs(graph: dict[str, list[str]], nodes: set[str]) -> set[str]:
        """end 로 갈 수 있는 stage 들(end 로 가는 간선을 가진 stage 와 그것으로 이어지는 stage)."""
        reverse: dict[str, set[str]] = defaultdict(set)
        for name, targets in graph.items():
            for target in targets:
                if target in nodes:
                    reverse[target].add(name)
        seen = {n for n, targets in graph.items() if END in targets}
        queue = deque(seen)
        while queue:
            for prev in reverse[queue.popleft()]:
                if prev not in seen:
                    seen.add(prev)
                    queue.append(prev)
        return seen

    # ---- 워커 포함 관계 ----
    def _check_containment(self) -> None:
        state: dict[str, int] = {}  # 1=방문 중, 2=완료
        stack: list[str] = []

        def visit(worker: str) -> bool:
            state[worker] = 1
            stack.append(worker)
            for child in sorted(self.containment.get(worker, ())):
                if state.get(child) == 1:
                    cycle = stack[stack.index(child):] + [child]
                    self.err(
                        "bp.worker-containment-cycle",
                        "워커 포함 관계에 순환이 있습니다: " + " -> ".join(cycle),
                        "/blueprint",
                    )
                    return True
                if state.get(child) is None and visit(child):
                    return True
            stack.pop()
            state[worker] = 2
            return False

        for worker in sorted(self.containment):
            if state.get(worker) is None and visit(worker):
                break


def analyze_blueprint(ctx: Ctx) -> BlueprintInfo:
    info = BlueprintInfo()
    blueprint = ctx.factory.get("blueprint")
    if not isinstance(blueprint, dict):
        return info
    info.present = True
    if "extends" in blueprint:
        info.complete = False
        ctx.check_ref("blueprint", blueprint["extends"], set(), ctx.factory_file, "/blueprint/extends", "§4.1")
        return info
    _Walker(ctx, info).run(blueprint)
    return info
