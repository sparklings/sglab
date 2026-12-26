# sglab 문서

sglab 은 **Open Factory Spec(OFS) v0.2.0 을 기반으로 한 소프트웨어 팩토리**다(2026-12-26 목표 수정: 학습 프로젝트가 아니라 팩토리 구현이 목표).
OFS 팩토리 디렉터리를 읽고 스펙에 맞는지 검사해 **진단(diagnostic)** 으로 알려 주는 명령줄 도구 `sglab validate` 를 만든다.
범위는 **파서 + 검증기**(P0), blueprint 를 따라가 보는 **미니 런타임**(`sglab simulate`, `sglab explore`), 그리고 stage 를 Claude Code CLI 로 실제 실행하는 **에이전트 실행**(`sglab run`)이다.

## 문서 지도

| 순서 | 문서 | 이럴 때 읽는다 |
|---|---|---|
| 1 | 이 문서 | 프로젝트와 OFS 가 무엇인지, 용어와 결정 사항을 알고 싶을 때 |
| 2 | [tutorial.md](tutorial.md) | 직접 손으로 따라 해 보고 싶을 때 (약 40분. 검증, 고장 내 보기, simulate·explore) |
| 3 | [usage.md](usage.md) | `validate`·`simulate`·`explore` 옵션, 종료 코드, JSON 출력 형식을 찾을 때 |
| 4 | [authoring-guide.md](authoring-guide.md) | 내 팩토리를 만들고 파일을 어디에 둘지 궁금할 때 |
| 5 | [diagnostics.md](diagnostics.md) | 진단 코드가 나왔는데 뜻과 해결법을 찾을 때 |
| 6 | [architecture.md](architecture.md) | 검증기·미니 런타임 소스를 읽거나 고치려 할 때 |
| 7 | [decisions.md](decisions.md) | 스펙이 답을 주지 않아 우리가 내린 해석을 확인할 때 |
| 8 | [scope.md](scope.md) | sglab 이 하지 않는 것, 보류한 결정, 범위 밖 항목을 확인할 때 |

## sglab 이 하는 일, 하지 않는 일

| 하는 일 | 하지 않는 일 |
|---|---|
| 팩토리 디렉터리 읽기, 형식 검사, 파일 사이 규칙 검사(`validate`) | 이슈 처리, 코드 배포 |
| 어디가 왜 틀렸는지 코드와 위치로 알려 주기 | 자동 수정 |
| blueprint 를 시나리오·정책대로 따라가 방문 경로 출력(`simulate`, 중첩 scope 포함) | `when` 의 자연어 판단, 공유 blueprint(`extends`) 해석 |
| 모든 경로·순환·막다른 stage·도달 불가 stage 분석(`explore`) | |
| 요청 하나를 blueprint 끝까지 에이전트로 실행, 게이트는 사람이 응답(`run`) | 격리(샌드박스), 비용 상한 |
| 멈춘 실행을 기록에서 이어서 하기(`run --resume`) | |

`simulate`·`explore` 는 **에이전트 없이** blueprint 만 따라간다. 분기는 시나리오 파일이 정하고, 규칙은 [decisions.md](decisions.md) 의 D19~D25 에 있다.
`run` 은 같은 순회에 에이전트를 꽂아 실제로 실행한다(D26~D54). 비용이 들고 격리가 없다. 대시보드, 컨테이너·VM 환경은 아직 만들지 않았고 보류 상태다. 범위를 넓히기 전에 먼저 결정한다([scope.md](scope.md)).

## OFS 란

OFS 는 Warp 가 공개한 **소프트웨어 팩토리를 파일로 선언하는 형식**이다
(<https://github.com/warpdotdev/open-factory-spec>, MIT, 기준 커밋 `131a6e0`, 2026-12-18).
"팩토리"는 에이전트들이 정해진 단계(stage)를 거쳐 소프트웨어 작업(이슈 분류 → 스펙 → 구현 → 리뷰)을 처리하는 구조다.
OFS 는 그 구조를 YAML 과 Markdown 파일로만 적는다.

### 핵심 용어

| 용어 | 뜻 |
|---|---|
| factory | 루트에 `factory.yaml` 이 있는 디렉터리 하나. 팩토리 전체 |
| worker | 에이전트 한 명의 정의(`workers/<이름>/worker.md`). 정확히 **1명의 foreman** 이 있어야 한다 |
| foreman | 팩토리를 총괄하는 worker. blueprint 의 최상위 worker 가 된다 |
| blueprint | 작업 흐름. `factory.yaml` 안의 `start`, `stages`, 전이(`to`) |
| stage | blueprint 의 한 단계. worker 한 명이 맡고, 다음 stage 로 가는 조건을 자연어(`when`)로 적는다 |
| gate | stage 안의 사람 승인 지점 |
| automation | 이슈 라벨, cron 같은 이벤트로 팩토리를 시작하는 규칙 |
| runner | worker 가 실행될 환경 정의 |
| scorer | LLM 으로 결과 품질을 채점하는 정의(label 로 합격·불합격 구분) |
| benchmark | 팩토리 성능을 재는 suite 와 task 묶음 |
| skill | 재사용 가능한 지침(`SKILL.md`) |
| webhook | 외부 이벤트 수신 정의 |

### 스펙의 성격

- **엄격한 핵심(strict core):** 알 수 없는 키는 오류다. 확장은 `x-` 로 시작하는 키만 허용한다.
- **중복 YAML 키는 반드시 거부**해야 한다. PyYAML 은 조용히 덮어쓰므로 이 프로젝트는 ruamel.yaml 을 쓴다.
- 전이 조건은 자연어다. 기계가 해석할 수 없으므로 검증기는 **구조**(참조가 존재하는지, 끝에 도달하는지)만 확인한다.
- 스펙이 답을 주지 않는 곳이 있다. 그 해석은 [decisions.md](decisions.md) 에 기록한다.

### Warp Factories 와의 관계

Warp Factories 는 Warp 의 상용 런타임이다. 공식 예제는 `schemaVersion: v1alpha1`, `workerRole: FOREMAN` 같은
**Warp 방언**을 쓰며 OFS 0.2.0 과 같지 않다.

- sglab 검증을 통과해도 Warp Factories 에서 그대로 실행된다는 뜻이 아니다.
- Warp 예제를 sglab 에 돌리면 `schema.const` 등으로 실패하는 것이 정상이다.
  (예제 26개에 돌려 충돌 없이 끝났다. 이상한 입력에도 죽지 않는다는 확인이다.)

## 이 프로젝트의 결정 사항

| 항목 | 결정 |
|---|---|
| 목적 | OFS 기반 소프트웨어 팩토리 sglab 구현(요청 → 결과물 → 실행·테스트·릴리즈, 대시보드·웹 UI) |
| 실행 환경 | Windows 11 네이티브. VM, 컨테이너, WSL 없음. 지정한 폴더 안에서 배포·테스트·삭제 |
| 격리 | 없음. 신뢰하는 코드와 요청만 돌린다(에이전트는 사용자 계정 권한으로 돈다) |
| 스택 | Python 3.14(uv), 추후 Flask, SQLite |
| 언어 | 식별자는 영어, 주석·문서는 한국어, OFS 용어는 원문 |
| 소스 위치 | `C:\Cloud Files\sglab` (OneDrive 밖) |
| 현재 단계 | **P0: 파서 + 검증기** 완료, **미니 런타임**(`simulate`, `explore`)과 **에이전트 실행**(`run`) 구현 |
| 운영 방향 | sglab 을 상시 운용하는 웹서비스(TCP **3944**)로 확장한다. 여러 개발자가 요구사항을 등록하고, **승인된 작업**이 완료될 때까지 팩토리 방식으로 진행하며, 결과물은 폴더 또는 TCP 포트(**4000**)로 확인한다. 아직 구현하지 않았다 |
| 프로젝트 수 | **하나**. OFS 에 다중 프로젝트 개념이 없으므로 sglab 도 프로젝트 하나만 운영한다. 운영 팩토리는 `factory/`(팩토리 루트) |
| 런타임 데이터 | 프로젝트 폴더(`C:\Cloud Files\sglab`) 안. 경로는 설정값으로 둔다 |
| 접속 범위·인증, 실행 안전장치 | 당분간 고려하지 않는다. 다중 사용자로 확장하는 시점은 사용자가 정한다 |
| 이후 | 상시 운용 웹서비스, 대시보드(보류). 에이전트 실행은 `sglab run` 으로 구현함 |

## 폴더 구성

| 폴더 | 역할 |
|---|---|
| `src/sglab/` | 검증기 코드와 OFS 스키마 사본(`ofs_schemas/`). 팩토리 정의는 들어 있지 않다 |
| `templates/` | **기준점.** 이 폴더의 팩토리(`templates/memo-app`)를 **복사해서** 쓴다. 직접 고치지 않는다 |
| `tests/fixtures/` | 시험용 입력. `broken/` 은 결함을 하나씩 넣은 고장 팩토리 10개, `scenarios/` 는 `simulate` 용 시나리오 예제 |
| `factory/` | 운영 팩토리 정의(OFS 파일). 프로젝트는 하나만 운영하므로 `factory/` 자체가 팩토리 루트다. `templates/memo-app` 을 복사해 만든 뒤 메모 앱(CRUD) 프로젝트에 맞게 고쳤다 |
| `workspace/` | sglab 으로 개발하는 코드가 생기는 곳. git 에서 제외한다 |

팩토리 정의는 OFS 가 정한 위치가 없다. 스펙은 "`factory.yaml` 이 있는 디렉터리"를 팩토리 루트로 정의할 뿐이다(SPEC §2).
Warp 의 예제 저장소도 예제 디렉터리를 통째로 복사해 자기 저장소의 루트나 하위 폴더에 두라고 안내한다.

## 현황

| 항목 | 상태 |
|---|---|
| P0 파서 + 검증기 | 완료 |
| 미니 런타임 | `simulate`(시나리오·정책, 중첩 scope), `explore`(모든 경로 분석) 구현. 둘 다 `--format json` 지원. 에이전트는 실행하지 않음 |
| 에이전트 실행 | `run`(요청 하나를 blueprint 끝까지 `claude -p` 로 실행, 게이트는 사람 응답, 기록은 `.sglab-run/`). 실제 호출은 비용이 든다 |
| 테스트 | 536 통과, 1 skip (`uv run pytest -q`) |
| 문서 | `docs/` 8종 |
| 운영 팩토리 `factory/` | 메모 앱(Flask + SQLite, CRUD) 프로젝트용으로 설정함 (`sglab validate factory` 진단 0건) |

## 문서 작성 규칙

- 한국어로 쓰고, 식별자와 OFS 용어(worker, blueprint, stage 등)는 원문을 유지한다.
- 문장은 평서형("~한다")으로 쓴다. 문서마다 첫머리에 대상과 목적을 한두 줄로 밝힌다.
- 명령은 프로젝트 루트(`sglab/`)에서 실행하는 것을 기준으로 쓴다.
- 줄바꿈은 LF 로 통일한다(`.gitattributes`, `.editorconfig`).
- 코드가 바뀌어 동작이 달라지면 해당 문서와 `CHANGELOG.md` 를 같이 고친다.
- 진단 코드를 추가하면 [diagnostics.md](diagnostics.md) 에, 스펙을 해석해야 했다면 [decisions.md](decisions.md) 에 추가한다.
- 문서에 비밀 값을 쓰지 않는다.
