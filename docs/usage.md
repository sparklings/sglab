# 사용법

모든 명령은 프로젝트 루트(`sglab/`)에서 실행한다.

## 준비

```powershell
uv sync                  # 가상환경(.venv)과 의존성 설치
uv run pytest -q         # 설치 확인용 테스트
```

필요한 것: `uv`(Python 3.14 를 uv 가 관리). 시스템 Python 은 쓰지 않는다.

> 이 노트북에서 `uv sync` 가 하드링크 오류(os error 396)나 "다른 프로세스가 사용 중"(os error 32)으로 실패하면
> `uv sync --no-cache` 로 설치한다. `pyproject.toml` 에 `link-mode = "copy"` 가 설정되어 있다.

## 명령

```
uv run sglab validate <팩토리 루트> [--format text|json] [--strict] [-v]
```

`uv run python -m sglab validate ...` 도 같다.

| 인자·옵션 | 뜻 |
|---|---|
| `<팩토리 루트>` | `factory.yaml` 이 있는 디렉터리 |
| `--format text` | 사람이 읽는 출력(기본값) |
| `--format json` | 기계가 읽는 JSON 출력 |
| `--strict` | 경고(warning)도 실패로 취급 |
| `-v`, `--verbose` | 정보(info) 진단도 표시. 기본은 숨기고 건수만 알린다 |

## simulate: blueprint 따라가 보기

```
uv run sglab simulate <팩토리 루트> [--scenario <시나리오.yaml>] [--policy first|last|loop] [--max-steps N]
```

에이전트는 실행하지 않는다. 분기와 게이트 응답을 **시나리오 파일**이 미리 정하고, 방문 경로를 출력한다.
예제: `tests/fixtures/scenarios/memo-app-revise.yaml`.

```yaml
transitions:               # stage(또는 start)를 떠날 때마다 앞에서부터 하나씩 소비
  triage: [spec]
  spec: [spec, implement]
  review: [implement, handoff]
gates:                     # 게이트가 있는 stage 를 방문할 때마다 하나씩 소비(기록만 함)
  schema_signoff: [revise, approved]
maxSteps: 30               # 전체 방문 상한(기본 50)
```

`to` 가 문자열인 stage 는 시나리오에 적지 않아도 된다.

**시나리오 없이 돌려 보기(`--policy`):** 시나리오가 정하지 않은 분기를 정책이 대신 고른다([D24](decisions.md#d24-시나리오-없는-정책-모드)).
`--scenario` 와 `--policy` 중 하나는 필요하고, 둘 다 주면 시나리오의 선택이 우선이다(`--policy`, `--max-steps` 는 시나리오 파일의 값보다 우선).

| 정책 | 고르는 방식 |
|---|---|
| `first` / `last` | 항상 첫 / 마지막 후보 |
| `loop` | 이미 지난 stage 로 되돌아가는 간선을 우선. 순환이 끝나지 않는 경우를 시험한다 |

```
uv run sglab simulate factory --policy loop --max-steps 8   # spec 수정 루프가 상한까지 도는 것을 확인
```

시나리오 파일에도 `policy: loop` 로 쓸 수 있다. 정책은 한 경로만 보므로 "순환이 없다"를 증명하지는 않는다.

**중첩 scope:** `stages` 를 가진 stage 는 들어가서 안쪽 `start` 부터 따라간다. 안쪽 `end` 는 그 scope 만 끝내고, 이어서 그 stage 자신의 `to` 를 고른다.
키는 그대로 stage 이름이고, 안쪽 `start.to` 가 목록일 때만 `<scope stage>/start` 키를 쓴다. 출력에서는 안쪽 stage 가 들여쓰기로 보이고 scope stage 에는 `[scope]` 가 붙는다([D23](decisions.md#d23-중첩-scope)).

 종료 상태는 `completed`, `stuck`(고를 항목 없음), `invalid-choice`(후보 밖),
`step-limit`, `unsupported`(공유 blueprint `extends`)다. 종료 코드는 `completed` 면 0, 그 밖은 1, 입력 오류(시나리오 형식, 팩토리 검증 오류, `--scenario`·`--policy` 둘 다 없음, `--max-steps` 가 1 미만)는 2.

## 종료 코드

| 코드 | 뜻 |
|---|---|
| 0 | 오류 없음 (`--strict` 이면 경고도 없음) |
| 1 | 검증 오류 발견 (`--strict` 이면 경고 포함) |
| 2 | 검증을 수행하지 못함 (경로가 디렉터리가 아님 등). 사유는 stderr |

`validate` 기준이다. `simulate` 의 종료 코드는 위 절을 본다.

스크립트나 CI 에서는 종료 코드로 판정한다.

## 텍스트 출력 읽는 법

```
ERROR   parse.duplicate-key [§3]
        factory.yaml:83
        중복된 키가 있습니다(SPEC §3은 거부를 요구). found duplicate key "name" ...

오류 1, 경고 0, 정보 1 (정보 1건은 -v 로 표시)  — <팩토리 루트>
```

| 부분 | 뜻 |
|---|---|
| `ERROR` / `WARNING` / `INFO` | 심각도 |
| `parse.duplicate-key` | 진단 코드. 의미와 해결법은 [diagnostics.md](diagnostics.md) |
| `[§3]` | 근거가 되는 SPEC 절. `[ext]` 이면 **스펙에 없는 sglab 자체 검사** |
| `factory.yaml:83` | 팩토리 루트 기준 파일과 줄 번호(알 수 있을 때만) |
| 마지막 줄 | 심각도별 건수 요약 |

## JSON 출력

```powershell
uv run sglab validate templates/memo-app --format json
```

```json
{
  "root": "C:\\...\\templates\\memo-app",
  "summary": { "errors": 0, "warnings": 0, "infos": 0 },
  "diagnostics": []
}
```

각 진단은 `severity`, `code`, `message`, `file`, `pointer`, `line`, `spec` 필드를 가진다.
`diagnostics` 에는 기본적으로 info 가 빠지고, `-v` 를 주면 포함된다.
`summary.infos` 는 `-v` 와 관계없이 전체 건수다.

## 심각도

| 심각도 | 뜻 | 종료 코드에 미치는 영향 |
|---|---|---|
| error | 스펙 위반. 팩토리가 유효하지 않다 | 항상 1 |
| warning | 의심스럽거나 확인할 수 없다 | `--strict` 일 때만 1 |
| info | 참고. 예: 파싱 실패로 검사를 건너뜀 | 없음 |

## 자주 쓰는 조합

```powershell
uv run sglab validate templates/memo-app                    # 기본 검사
uv run sglab validate <경로> -v                            # 정보까지 보기
uv run sglab validate <경로> --strict                      # CI 처럼 경고도 막기
uv run sglab validate <경로> --format json > result.json   # 결과 저장
```

## 알아 둘 동작

- **파싱 실패가 있으면 파일 간 검사를 건너뛴다.** 읽지 못한 파일을 전제로 한 거짓 오류를 막기 위해서다.
  이때 `inv.skipped-parse-errors`(info)가 표시된다. 파싱 오류를 고치면 나머지 검사가 이어서 실행된다.
- **공유 컴포넌트(`warp/...`, imports)는 해석하지 않는다.** 확인할 수 없는 참조는 경고로 알린다.
- 통과는 "OFS v0.2.0 형식에 맞는다"는 뜻이다. 실제 실행 가능 여부와는 무관하다.
