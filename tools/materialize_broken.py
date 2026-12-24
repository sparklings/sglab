"""정상 샘플(templates/memo-app)에 결함을 하나씩 주입해 tests/fixtures/broken/<case>/ 를 만든다.

사용법:  uv run python tools/materialize_broken.py

각 케이스 디렉터리에는 EXPECT.txt 가 있고, 검증기가 반드시 내야 하는 진단 코드가 적혀 있다.
`tests/test_broken_examples.py` 가 이 약속을 확인한다. 케이스를 추가하려면 CASES 에 한 줄을 더하면 된다.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "templates" / "memo-app"
TARGET = ROOT / "tests" / "fixtures" / "broken"


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise SystemExit(f"{path} 에 {old!r} 이(가) 없습니다. 샘플이 바뀌었는지 확인하세요.")
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def append(path: Path, extra: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8", newline="\n")


# (케이스 이름, 기대 진단 코드, 설명, 결함 주입 함수)
CASES: list[tuple[str, str, str, Callable[[Path], None]]] = [
    (
        "duplicate-key",
        "parse.duplicate-key",
        "factory.yaml 에 name 키가 두 번 나온다. PyYAML 은 조용히 덮어쓰지만 SPEC §3 은 거부를 요구한다.",
        lambda r: append(r / "factory.yaml", "\nname: other-name\n"),
    ),
    (
        "unknown-key",
        "schema.additionalProperties",
        "worker.md 에 스키마에 없는 키(bogus)가 있다. 확장은 x- 접두 키만 허용된다(SPEC §1).",
        lambda r: edit(r / "workers" / "triager" / "worker.md", "workerRole: triage\n", "workerRole: triage\nbogus: 1\n"),
    ),
    (
        "two-foremen",
        "inv.foreman-count",
        "foreman 이 2명이다. 유효한 foreman 은 정확히 1명이어야 한다(SPEC §5.2).",
        lambda r: edit(r / "workers" / "triager" / "worker.md", "workerRole: triage", "workerRole: foreman"),
    ),
    (
        "root-worker-not-foreman",
        "bp.root-worker-not-foreman",
        "blueprint 루트 scope 의 worker 가 foreman 이 아니다(SPEC §5.3).",
        lambda r: edit(r / "factory.yaml", "blueprint:\n  worker: foreman", "blueprint:\n  worker: triager"),
    ),
    (
        "end-unreachable",
        "bp.end-unreachable",
        "handoff 가 end 대신 review 로 돌아가서 어떤 경로로도 end 에 닿지 못한다(SPEC §5.3).",
        lambda r: edit(r / "factory.yaml", "      to: end\n", "      to: review\n"),
    ),
    (
        "prompt-file-missing",
        "bp.prompt-file-missing",
        "stage 의 prompt.file 이 가리키는 stages/review.md 가 없다(SPEC §5.3).",
        lambda r: (r / "stages" / "review.md").unlink(),
    ),
    (
        "stage-unknown-in-automation",
        "inv.stage-unknown",
        "automation 이 blueprint 에 없는 stage 를 지정한다(SPEC §5.4).",
        lambda r: edit(r / "automations" / "weekly-review-sweep" / "automation.md", "stage: review", "stage: nowhere"),
    ),
    (
        "scorer-no-failing-label",
        "inv.scorer-no-failing-label",
        "passingScore 가 0.0 이라 통과하지 못하는 label 이 없다. 통과와 실패 label 이 모두 필요하다(SPEC §5.7).",
        lambda r: edit(r / "scorers" / "implementation-quality" / "scorer.md", "passingScore: 0.8", "passingScore: 0.0"),
    ),
    (
        "suite-task-missing-file",
        "inv.suite-task-missing-file",
        "suite.yaml 의 tasks 에 있는 항목의 파일이 없다(SPEC §5.8).",
        lambda r: edit(r / "benchmarks" / "implementation-bench" / "suite.yaml", "  - add-memo-search", "  - add-memo-search\n  - ghost-task"),
    ),
    (
        "webhook-credential-header",
        "inv.webhook-header-credential",
        "deliveryIdHeader 가 자격 증명 헤더(Authorization)다(SPEC §5.6).",
        lambda r: edit(r / "webhooks" / "ci-status.yaml", "X-GitHub-Delivery", "Authorization"),
    ),
]


def main() -> None:
    if TARGET.exists():
        shutil.rmtree(TARGET)
    for name, code, description, inject in CASES:
        case = TARGET / name
        shutil.copytree(SOURCE, case)
        inject(case)
        (case / "EXPECT.txt").write_text(f"{code}\n{description}\n", encoding="utf-8", newline="\n")
        print(f"{name:32} -> {code}")


if __name__ == "__main__":
    main()
