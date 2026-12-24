"""팩토리 디렉터리 트리를 읽어 리소스 목록으로 만든다. (SPEC §2 디렉터리 구조, §3 파일 형식)

- 읽을 수 없는 파일은 예외 대신 진단으로 기록하고 계속 진행한다(한 번에 모든 문제를 보이기 위해).
- 리소스의 이름(identity)은 **경로에서** 정해진다(SPEC §2). 파일 안 필드로 정하지 않는다.
- 심볼릭 링크는 따라가지 않는다(SPEC §2 SHOULD NOT). 건너뛰고 경고한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .diagnostics import Diagnostic, OfsParseError
from .parse import parse_markdown, parse_yaml_mapping

# 리소스 종류 -> 검증에 쓸 스키마 파일. 스키마가 없는 종류는 None.
SCHEMA_OF_KIND: dict[str, str | None] = {
    "factory": "factory.schema.json",
    "import": "import.schema.json",
    "worker": "worker.schema.json",
    "automation": "automation.schema.json",
    "runner": "runner.schema.json",
    "webhook": "webhook.schema.json",
    "scorer": "scorer.schema.json",
    "benchmark-suite": "benchmark-suite.schema.json",
    "benchmark-task": "benchmark-task.schema.json",
    "skill": None,
}


@dataclass
class Resource:
    kind: str  # SCHEMA_OF_KIND 의 키
    name: str  # 경로에서 정해진 이름. 직접 가져온 덮어쓰기는 "@alias/name"
    path: str  # 팩토리 루트 기준 상대 경로(/ 구분)
    data: dict  # YAML 매핑 또는 frontmatter
    body: str | None = None  # Markdown 본문(worker/automation/scorer)

    @property
    def schema(self) -> str | None:
        return SCHEMA_OF_KIND[self.kind]


@dataclass
class FactoryTree:
    root: Path
    resources: list[Resource] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[Resource]:
        return [r for r in self.resources if r.kind == kind]

    @property
    def factory(self) -> Resource | None:
        found = self.of_kind("factory")
        return found[0] if found else None


def _is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


class _Loader:
    def __init__(self, root: Path):
        self.root = root
        self.tree = FactoryTree(root)

    # ---- 기본 도구 ----
    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def diag(self, severity: str, code: str, message: str, path: Path | None = None, spec: str = "§2"):
        self.tree.diagnostics.append(
            Diagnostic(severity, code, message, file=self.rel(path) if path else "", spec=spec)  # type: ignore[arg-type]
        )

    def children(self, directory: Path) -> list[Path]:
        """심볼릭 링크는 건너뛰고 경고한다. 이름순으로 정렬해 결과를 결정적으로 만든다."""
        if not directory.is_dir() or _is_link(directory):
            return []
        out = []
        for child in sorted(directory.iterdir(), key=lambda p: p.name):
            if _is_link(child):
                self.diag("warning", "layout.symlink-skipped", "심볼릭 링크는 따라가지 않습니다.", child)
                continue
            out.append(child)
        return out

    def read_text(self, path: Path) -> str | None:
        try:
            return path.read_bytes().decode("utf-8")
        except UnicodeDecodeError as err:
            self.tree.diagnostics.append(
                Diagnostic("error", "parse.encoding", f"UTF-8 이 아닙니다: {err.reason}", self.rel(path), spec="§3")
            )
        except OSError as err:
            self.tree.diagnostics.append(
                Diagnostic("error", "parse.unreadable", f"읽을 수 없습니다: {err}", self.rel(path), spec="§3")
            )
        return None

    def add_yaml(self, kind: str, name: str, path: Path) -> None:
        text = self.read_text(path)
        if text is None:
            return
        try:
            data = parse_yaml_mapping(text)
        except OfsParseError as err:
            self.tree.diagnostics.append(err.to_diagnostic(self.rel(path)))
            return
        self.tree.resources.append(Resource(kind, name, self.rel(path), data))

    def add_markdown(self, kind: str, name: str, path: Path) -> None:
        text = self.read_text(path)
        if text is None:
            return
        try:
            doc = parse_markdown(text)
        except OfsParseError as err:
            self.tree.diagnostics.append(err.to_diagnostic(self.rel(path)))
            return
        self.tree.resources.append(Resource(kind, name, self.rel(path), doc.frontmatter, doc.body))

    # ---- 디렉터리별 발견 규칙 ----
    def discover_dir_resources(self, top: str, kind: str, filename: str) -> None:
        """`<top>/<name>/<filename>` 과 `<top>/@<alias>/<name>/<filename>` 형태."""
        base = self.root / top
        for entry in self.children(base):
            if not entry.is_dir():
                self.diag("warning", "layout.unexpected-file", f"{top}/ 바로 아래에는 디렉터리만 둡니다.", entry)
            elif entry.name.startswith("@"):
                for sub in self.children(entry):
                    self._dir_resource(kind, filename, sub, f"{entry.name}/{sub.name}")
            else:
                self._dir_resource(kind, filename, entry, entry.name)

    def _dir_resource(self, kind: str, filename: str, directory: Path, name: str) -> None:
        target = directory / filename
        if not directory.is_dir():
            self.diag("warning", "layout.unexpected-file", "디렉터리가 아닙니다.", directory)
        elif not target.is_file():
            self.diag("warning", "layout.missing-file", f"{filename} 이(가) 없는 디렉터리입니다.", directory)
        else:
            self.add_markdown(kind, name, target)

    def discover_yaml_files(self, top: str, kind: str, *, allow_yml: bool = False) -> None:
        """`<top>/<name>.yaml` 과 `<top>/@<alias>/<name>.yaml` 형태."""
        base = self.root / top
        for entry in self.children(base):
            if entry.is_dir() and entry.name.startswith("@"):
                for sub in self.children(entry):
                    self._yaml_file(kind, sub, f"{entry.name}/{sub.stem}", allow_yml)
            else:
                self._yaml_file(kind, entry, entry.stem, allow_yml)

    def _yaml_file(self, kind: str, path: Path, name: str, allow_yml: bool) -> None:
        suffixes = {".yaml", ".yml"} if allow_yml else {".yaml"}
        if path.is_file() and path.suffix in suffixes:
            self.add_yaml(kind, name, path)
        else:
            self.diag("warning", "layout.unexpected-file", "스펙이 정한 이름 형식이 아니라서 무시합니다.", path)

    def discover_benchmarks(self) -> None:
        for suite_dir in self.children(self.root / "benchmarks"):
            if not suite_dir.is_dir():
                self.diag("warning", "layout.unexpected-file", "benchmarks/ 바로 아래에는 디렉터리만 둡니다.", suite_dir)
                continue
            suite_file = suite_dir / "suite.yaml"
            if suite_file.is_file():
                self.add_yaml("benchmark-suite", suite_dir.name, suite_file)
            else:
                self.diag("warning", "layout.missing-file", "suite.yaml 이(가) 없는 디렉터리입니다.", suite_dir)
            for task in self.children(suite_dir / "tasks"):
                if task.is_file() and task.suffix == ".yaml":
                    self.add_yaml("benchmark-task", f"{suite_dir.name}/{task.stem}", task)
                else:
                    self.diag("warning", "layout.unexpected-file", "tasks/ 에는 <task-slug>.yaml 만 둡니다.", task)

    def discover_skills(self) -> None:
        """`skills/**/SKILL.md` 와 `workers/<name>/skills/**/SKILL.md`. 스키마는 없다(Agent Skills 형식)."""
        roots = [self.root / "skills"] + [
            w / "skills" for w in self.children(self.root / "workers") if w.is_dir() and not w.name.startswith("@")
        ]
        for skills_root in roots:
            for path in self._walk_skill_files(skills_root):
                scope = self.rel(skills_root)
                name = f"{scope}/{path.parent.relative_to(skills_root).as_posix()}"
                self.add_markdown("skill", name, path)

    def _walk_skill_files(self, directory: Path) -> list[Path]:
        found = []
        for child in self.children(directory):
            if child.is_dir():
                found.extend(self._walk_skill_files(child))
            elif child.name == "SKILL.md":
                found.append(child)
        return found

    def run(self) -> FactoryTree:
        factory_file = self.root / "factory.yaml"
        if factory_file.is_file():
            self.add_yaml("factory", "factory", factory_file)
        else:
            self.diag("error", "layout.missing-factory-yaml", "루트에 factory.yaml 이 없습니다(정확히 1개 필요).", spec="§2")
        self.discover_yaml_files("imports", "import", allow_yml=True)
        self.discover_dir_resources("workers", "worker", "worker.md")
        self.discover_dir_resources("automations", "automation", "automation.md")
        self.discover_yaml_files("runners", "runner")
        self.discover_yaml_files("webhooks", "webhook")
        self.discover_dir_resources("scorers", "scorer", "scorer.md")
        self.discover_benchmarks()
        self.discover_skills()
        if (self.root / "routers").exists():
            self.diag(
                "info",
                "layout.routers-unsupported",
                "routers/ 는 SPEC 에 언급되지만 스키마와 설명이 없어 검증하지 않습니다(docs/decisions.md D9).",
                spec="§2",
            )
        return self.tree


def load_factory(root: str | Path) -> FactoryTree:
    root = Path(root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"팩토리 디렉터리가 아닙니다: {root}")
    return _Loader(root).run()
