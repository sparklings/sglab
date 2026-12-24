"""불변식 검사들이 공유하는 컨텍스트와 참조(`<alias>/<name>`) 해석.

이 검증기는 **공유 컴포넌트를 내려받아 해석하지 않는다.** SPEC §4.1 은 런타임이 해석에 실패하면
조용히 넘어가지 말고 오류를 내라고 하지만, 검증기는 그것을 확인할 수단이 없다.
그래서 해석 불가능한 참조는 `inv.shared-unresolved` **경고**로 드러내고, 그 참조에 의존하는
검사(예: foreman 개수)는 "검증 불가" 경고로 낮춘다. (docs/decisions.md D12, D13 참고)
"""

from __future__ import annotations

from typing import Any, Literal

from .diagnostics import Diagnostic, Severity
from .loader import FactoryTree, Resource

RESERVED_ALIASES = {"warp", "team"}  # SPEC §4.1: import alias 로 쓸 수 없다

RefKind = Literal["local", "warp", "import", "undefined-alias"]


def as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def strip_selector(ref: str) -> str:
    """`warp/core/task-worker@^1` -> `warp/core/task-worker` (SPEC §4.1 selector)."""
    base, sep, _ = ref.rpartition("@")
    return base if sep and base else ref


def classify_ref(ref: str, aliases: set[str]) -> RefKind:
    base = strip_selector(ref)
    if "/" not in base:
        return "local"
    alias = base.split("/", 1)[0]
    if alias == "warp":
        return "warp"
    return "import" if alias in aliases else "undefined-alias"


class Ctx:
    def __init__(self, tree: FactoryTree):
        self.tree = tree
        factory = tree.factory
        self.factory: dict = factory.data if factory else {}
        self.factory_file = factory.path if factory else "factory.yaml"
        self.workers: dict[str, Resource] = {r.name: r for r in tree.of_kind("worker")}
        self.local_worker_names = {n for n in self.workers if not n.startswith("@")}
        self.runner_names = {r.name for r in tree.of_kind("runner")}
        self.import_aliases = {r.name for r in tree.of_kind("import")}
        self.diags: list[Diagnostic] = []
        self.shared_refs_seen = False  # 해석 못 한 공유 참조가 하나라도 있었는가

    @property
    def shared_possible(self) -> bool:
        """공유 컴포넌트가 '유효 워커/foreman'을 공급할 수 있는가 (해석 불가 상태인가)."""
        return (
            bool(self.import_aliases)
            or self.shared_refs_seen
            or any("extends" in r.data for r in self.workers.values())
        )

    def add(self, severity: Severity, code: str, message: str, file: str, pointer: str = "", spec: str = "") -> None:
        self.diags.append(Diagnostic(severity, code, message, file=file, pointer=pointer, spec=spec))

    def error(self, code: str, message: str, file: str, pointer: str = "", spec: str = "") -> None:
        self.add("error", code, message, file, pointer, spec)

    def warning(self, code: str, message: str, file: str, pointer: str = "", spec: str = "") -> None:
        self.add("warning", code, message, file, pointer, spec)

    def info(self, code: str, message: str, file: str, pointer: str = "", spec: str = "") -> None:
        self.add("info", code, message, file, pointer, spec)

    # ---- 참조 확인 ----
    def check_ref(self, what: str, ref: Any, local_names: set[str], file: str, pointer: str, spec: str) -> None:
        """로컬 이름 또는 `<alias>/<name>` 공유 참조를 확인한다. None(상속)과 비문자열은 건너뛴다."""
        if not isinstance(ref, str):
            return
        kind = classify_ref(ref, self.import_aliases)
        if kind == "local":
            if ref not in local_names:
                self.error("inv.ref-unknown", f"{what} '{ref}' 을(를) 찾을 수 없습니다.", file, pointer, spec)
        elif kind == "undefined-alias":
            alias = strip_selector(ref).split("/", 1)[0]
            self.error(
                "inv.import-alias-undefined",
                f"{what} '{ref}' 의 alias '{alias}' 가 imports/{alias}.yaml 로 선언되지 않았습니다.",
                file,
                pointer,
                "§4.1",
            )
        else:
            self.shared_refs_seen = True
            origin = "Warp 호스팅" if kind == "warp" else f"imports/{ref.split('/', 1)[0]}.yaml"
            self.warning(
                "inv.shared-unresolved",
                f"{what} '{ref}' 은(는) 공유 컴포넌트({origin})라 이 검증기가 해석하지 않습니다. "
                "SPEC 은 런타임이 해석에 실패하면 오류로 보고하라고 요구합니다.",
                file,
                pointer,
                "§4.1",
            )

    def check_runner(self, ref: Any, file: str, pointer: str) -> None:
        self.check_ref("runner", ref, self.runner_names, file, pointer, "§5.2")

    def check_worker(self, ref: Any, file: str, pointer: str, spec: str = "§5.2") -> None:
        self.check_ref("worker", ref, self.local_worker_names, file, pointer, spec)
