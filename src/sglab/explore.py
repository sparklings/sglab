"""탐색 모드: 시나리오 없이 blueprint 의 **모든 경로**를 분석한다. (docs/decisions.md D25)

정책 모드(`runtime`)는 한 경로만 따라가지만, 여기서는 blueprint 를 상태 그래프로 보고 전체를 본다.
`when` 은 자연어라서 어느 간선이 참인지 알 수 없으므로 **모든 간선이 가능하다고 가정**한다(최악의 경우를 포함한 상한).

노드는 둘이다.
- ("at", 경로): 그 stage 를 방문 중. 경로는 중첩 scope stage 이름들을 거쳐 stage 이름으로 끝난다.
- ("leave", 경로): 중첩 scope stage 의 안쪽이 `end` 로 끝나 바깥 stage 의 `to` 를 고르기 직전.
끝은 ("end",) 하나다. `extends`(공유 blueprint)는 내려받지 않으므로 더 가지 않는 불투명 노드로 두고 `unsupported` 로 알린다.

분석:
- 완료 경로: 같은 노드를 두 번 지나지 않는 start→end 경로(상한 있음).
- 순환: 강연결 요소(SCC). 경로 개수 상한과 무관하다. end 로 갈 수 있으면 탈출 가능(escapable).
- 막다른 stage(traps): 도달할 수 있지만 end 로 갈 수 없는 stage. 불투명 노드가 막고 있는 경우는 제외한다.
- 도달 불가 stage: start 에서 닿지 않는 stage(스펙은 허용한다).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .context import as_dict
from .runtime import END, ScenarioError, _candidates, load_blueprint

DEFAULT_LIMIT = 50
_MAX_EXPANSIONS = 200_000  # 경로 열거가 지수적으로 커지는 것을 막는 안전장치

Node = tuple  # ("start",) | ("at", path) | ("leave", path) | ("end",)
_START: Node = ("start",)
_END: Node = ("end",)


@dataclass
class Loop:
    stages: list[str]  # 순환을 이루는 stage 들(발견 순서)
    escapable: bool  # 순환 안에서 end 로 나갈 수 있는가

    def to_dict(self) -> dict[str, Any]:
        return {"stages": list(self.stages), "escapable": self.escapable}

    def describe(self) -> str:
        """순환은 SCC(서로 되돌아올 수 있는 묶음)라서 3개 이상이면 순서가 하나로 정해지지 않는다. 화살표로 순서를 꾸미지 않는다."""
        if len(self.stages) == 1:
            return f"{self.stages[0]} → {self.stages[0]}"
        if len(self.stages) == 2:
            return f"{self.stages[0]} ⇄ {self.stages[1]}"
        return f"묶음 {{{', '.join(self.stages)}}}"


@dataclass
class ExploreResult:
    paths: list[list[str]] = field(default_factory=list)
    truncated: bool = False  # 경로 열거가 상한에서 멈췄는가
    can_complete: bool = False  # start 에서 end 에 도달할 수 있는가
    loops: list[Loop] = field(default_factory=list)
    traps: list[str] = field(default_factory=list)
    unreachable: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    reachable_stages: int = 0

    @property
    def ok(self) -> bool:
        """end 에 도달할 수 있고 막다른 stage 가 없다. 순환과 도달 불가 stage 는 실패로 보지 않는다."""
        return self.can_complete and not self.traps

    def to_dict(self) -> dict[str, Any]:
        """`explore --format json`. 키 이름은 공개 계약이다(docs/usage.md)."""
        return {
            "ok": self.ok,
            "canComplete": self.can_complete,
            "truncated": self.truncated,
            "reachableStages": self.reachable_stages,
            "paths": [list(p) for p in self.paths],
            "loops": [lp.to_dict() for lp in self.loops],
            "traps": list(self.traps),
            "unreachable": list(self.unreachable),
            "unsupported": list(self.unsupported),
        }

    def format(self) -> str:
        out = [f"탐색 결과 — 도달 가능한 stage {self.reachable_stages}개"]
        shown = "" if not self.truncated else " (일부만 표시: 상한에서 멈춤)"
        out.append(f"\n완료 경로 {len(self.paths)}개{shown}:" if self.paths else "\n완료 경로: 없음")
        out += [f"  {i}. {' → '.join(p)}" for i, p in enumerate(self.paths, 1)]
        if self.loops:
            out.append(f"\n순환 {len(self.loops)}개 (시나리오·정책으로 돌릴 때 상한이 필요):")
            for lp in self.loops:
                out.append(f"  - {lp.describe()}  [{'end 로 나갈 수 있음' if lp.escapable else '탈출 불가'}]")
        else:
            out.append("\n순환: 없음")
        out.append(f"\n막다른 stage: {', '.join(self.traps) if self.traps else '없음'}" + ("  (도달하면 end 에 갈 수 없다)" if self.traps else ""))
        out.append(f"start 에서 도달할 수 없는 stage: {', '.join(self.unreachable) if self.unreachable else '없음'}")
        if self.unsupported:
            out.append(f"지원하지 않는 stage(공유 blueprint extends): {', '.join(self.unsupported)} — 이 stage 이후는 분석하지 못했다")
        verdict = "end 에 도달할 수 있고 막다른 stage 가 없다" if self.ok else (
            "막다른 stage 가 있다" if self.traps else "end 에 도달하는 경로를 확인하지 못했다"
        )
        out.append(f"\n판정: {verdict}")
        return "\n".join(out)


def _lookup(blueprint: dict, path: tuple[str, ...]) -> dict:
    scope: dict = blueprint
    for name in path:
        scope = as_dict(as_dict(scope.get("stages")).get(name))
    return scope


def _goto(path: tuple[str, ...], target: str) -> Node:
    """`path` 의 stage 에서 `target`(형제 stage 또는 end)으로 갈 때의 다음 노드."""
    parent = path[:-1]
    if target == END:
        return ("leave", parent) if parent else _END
    return ("at", (*parent, target))


def _successors(blueprint: dict, node: Node) -> list[Node]:
    kind = node[0]
    if kind == "start":
        return [("at", (t,)) for t in _candidates(as_dict(blueprint.get("start")).get("to"))]
    if kind == "at":
        path = node[1]
        stage = _lookup(blueprint, path)
        if "extends" in stage:
            return []  # 불투명
        if "stages" in stage:  # 중첩 scope 로 들어간다
            return [("at", (*path, t)) for t in _candidates(as_dict(stage.get("start")).get("to"))]
        return [_goto(path, t) for t in _candidates(stage.get("to"))]
    if kind == "leave":  # 중첩 scope 가 끝났다: scope stage 자신의 to
        path = node[1]
        return [_goto(path, t) for t in _candidates(_lookup(blueprint, path).get("to"))]
    return []  # end


def _label(node: Node) -> str | None:
    return "/".join(node[1]) if node[0] == "at" else None


def _stage_name(node: Node) -> str:
    return node[1][-1]


def _all_stage_names(scope: dict) -> list[str]:
    names: list[str] = []
    for name, raw in as_dict(scope.get("stages")).items():
        names.append(name)
        names += _all_stage_names(as_dict(raw))
    return names


def _build_graph(blueprint: dict) -> dict[Node, list[Node]]:
    graph: dict[Node, list[Node]] = {}
    queue = deque([_START])
    while queue:
        node = queue.popleft()
        if node in graph:
            continue
        graph[node] = list(dict.fromkeys(_successors(blueprint, node)))
        queue.extend(n for n in graph[node] if n not in graph)
    return graph


def _can_reach(graph: dict[Node, list[Node]], goals: set[Node]) -> set[Node]:
    reverse: dict[Node, list[Node]] = {n: [] for n in graph}
    for node, nexts in graph.items():
        for nxt in nexts:
            reverse[nxt].append(node)
    seen, queue = set(goals), deque(goals)
    while queue:
        for prev in reverse.get(queue.popleft(), []):
            if prev not in seen:
                seen.add(prev)
                queue.append(prev)
    return seen


def _sccs(graph: dict[Node, list[Node]]) -> list[list[Node]]:
    """Tarjan. 크기 2 이상이거나 자기 자신으로 가는 간선이 있는 요소만 순환으로 돌려준다."""
    index: dict[Node, int] = {}
    low: dict[Node, int] = {}
    stack: list[Node] = []
    on_stack: set[Node] = set()
    found: list[list[Node]] = []
    counter = 0

    def visit(v: Node) -> None:
        nonlocal counter
        index[v] = low[v] = counter
        counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in graph[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or v in graph[v]:
                found.append(comp)

    for node in graph:
        if node not in index:
            visit(node)
    return found


def _enumerate_paths(graph: dict[Node, list[Node]], limit: int) -> tuple[list[list[str]], bool]:
    paths: list[list[str]] = []
    truncated = False
    expansions = 0
    walk: list[Node] = []
    on_path: set[Node] = set()

    def dfs(node: Node) -> None:
        nonlocal truncated, expansions
        if truncated:
            return
        expansions += 1
        if expansions > _MAX_EXPANSIONS:
            truncated = True
            return
        if node == _END:
            if len(paths) >= limit:
                truncated = True
                return
            paths.append([lbl for n in walk if (lbl := _label(n))])
            return
        walk.append(node)
        on_path.add(node)
        for nxt in graph[node]:
            if nxt not in on_path:  # 되돌아가는 간선은 순환 분석(SCC)이 맡는다
                dfs(nxt)
        on_path.discard(node)
        walk.pop()

    dfs(_START)
    return paths, truncated


def explore(root: str | Path, limit: int = DEFAULT_LIMIT) -> ExploreResult:
    """`root` 팩토리 blueprint 의 모든 경로·순환·막다른 stage 를 분석한다."""
    if limit < 1:
        raise ScenarioError("limit 는 1 이상의 정수여야 합니다.")
    blueprint = load_blueprint(root)
    result = ExploreResult()
    if "extends" in blueprint:
        result.unsupported = ["(blueprint 전체)"]
        return result

    graph = _build_graph(blueprint)
    at_nodes = [n for n in graph if n[0] == "at"]
    opaque = {n for n in at_nodes if "extends" in _lookup(blueprint, n[1])}
    result.unsupported = sorted({_stage_name(n) for n in opaque})
    result.reachable_stages = len({_stage_name(n) for n in at_nodes})
    result.can_complete = _END in graph

    result.paths, result.truncated = _enumerate_paths(graph, limit)

    can_end = _can_reach(graph, {_END})
    # 불투명 노드 뒤는 알 수 없으므로 막다른 길로 세지 않는다.
    unknown_ok = _can_reach(graph, {_END, *opaque})
    result.traps = sorted({_stage_name(n) for n in at_nodes if n not in unknown_ok})

    for comp in _sccs(graph):
        ordered = [n for n in graph if n in set(comp) and n[0] == "at"]
        if not ordered:
            continue
        result.loops.append(Loop([_label(n) for n in ordered], escapable=any(n in can_end for n in comp)))  # type: ignore[misc]

    visited = {_stage_name(n) for n in at_nodes}
    result.unreachable = sorted(set(_all_stage_names(blueprint)) - visited)
    return result
