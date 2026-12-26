# 구조: 검증기와 미니 런타임은 어떻게 동작하나

소스를 읽거나 규칙을 추가하려는 사람을 위한 문서다.

## 큰 그림

```
sglab validate <루트>
        │
   cli.py  ── 인자 해석, 출력, 종료 코드
        │
  validate.py: validate_factory(root)
        │
  ┌─────┴───────────────────────────────────────────┐
  1. loader.py   (+ parse.py)   디렉터리 발견, 파일 파싱 → FactoryTree
  2. schema_validate.py         파일 하나씩 JSON Schema 검증
  3. invariants.py (+ context.py, blueprint.py)   파일 사이 규칙
  └─────────────────────────────────────────────────┘
        │
  진단 목록을 정렬해 ValidationResult 로 반환
```

원칙은 **단계마다 책임을 나누고, 앞 단계의 실패가 뒤 단계의 거짓 오류가 되지 않게** 하는 것이다.

### 미니 런타임

```
sglab simulate / explore <루트>
        │
   cli.py
        │
  runtime.load_blueprint(root)   ← validate_factory 를 먼저 돌려 오류가 있으면 거부(ScenarioError)
        │
  ┌─────┴──────────────────────────┐
  runtime.simulate   시나리오·정책이 고른 한 경로를 따라가 Trace 를 만든다 (중첩 scope 는 재귀)
  explore.explore    blueprint 를 상태 그래프로 만들어 모든 경로·순환(SCC)·막다른 stage 를 분석
  └────────────────────────────────┘
```

세 가지 모두 **검증을 통과한 팩토리만** 다룬다. `simulate`·`explore` 는 에이전트를 실행하지 않고, `extends`(공유 blueprint)는 내려받지 않으므로 `unsupported` 로 멈춘다.
실행 의미(전이 선택, 게이트, 상한, 중첩 scope, 정책, 탐색)는 [decisions.md](decisions.md) 의 D19~D25 다.
`sglab run` 은 `runtime.simulate` 에 `Executor`(`executor.AgentExecutor`)를 꽂아 쓴다. 시나리오 대신 에이전트가 분기를 고르고 사람이 게이트에 응답하며, `agent.call_agent` 가 `claude -p` 를 한 번 실행한다. 규칙은 D26~D54 이다.

## 모듈별 책임

| 모듈 | 책임 | 하지 않는 일 |
|---|---|---|
| `parse.py` | 텍스트를 데이터로 바꾼다. YAML 매핑 파싱(중복 키 거부), Markdown frontmatter 분리, BOM·CRLF 정규화 | 파일 시스템 접근, 스키마 검사 |
| `loader.py` | `factory.yaml` 부터 workers, automations, runners, webhooks, scorers, benchmarks, skills 를 찾아 `Resource` 로 담는다. 구조 문제(`layout.*`)와 파싱 오류를 진단으로 남긴다 | 스키마·의미 검사 |
| `schema_validate.py` | 리소스 종류별로 `ofs_schemas/` 의 JSON Schema(2020-12)를 적용 | 파일 사이 규칙 |
| `context.py` | 불변식 검사가 공유하는 도구. `Ctx`(진단 수집), 참조 분류(local, warp, import, 정의되지 않은 별칭), `check_ref` | 규칙 자체 |
| `invariants.py` | SPEC §5 의 **파일 사이** 규칙. factory, worker, automation, webhook, scorer, benchmark 별 함수 | 스키마가 잡는 규칙 재검사 |
| `blueprint.py` | blueprint 그래프 분석(이름 유일성, 전이 대상, end 도달성, 워커 포함 순환, prompt 파일) | |
| `validate.py` | 위 단계를 묶는 진입점. 파싱 실패가 있으면 3단계를 건너뜀 | |
| `explore.py` | 탐색 모드. blueprint 를 상태 그래프로 보고 모든 완료 경로, 순환(SCC), 막다른 stage, 도달 불가 stage 를 분석한다 | `when` 의 참거짓 판단, 공유 blueprint(`extends`) 해석 |
| `runtime.py` | 미니 런타임. 검증을 통과한 팩토리의 blueprint 를 시나리오대로 따라가며 방문 기록(`Trace`)을 만든다 | 공유 blueprint(`extends`) 해석. 에이전트는 `executor` 를 받았을 때만 실행 |
| `agent.py` | `claude -p` 한 번 호출: 명령 구성(안전 플래그, 역할별 도구, 허용 목록), 타임아웃과 프로세스 트리 종료, 출력 파싱 | 프롬프트 내용, blueprint 해석 |
| `deliverable.py` | 작업 폴더를 git 저장소로 다룸(`ensure_repo`, 커밋, `run/<id>` 태그). 에이전트가 아니라 sglab 이 git 을 부른다 | 실행 순회 |
| `verify.py` | verify stage: pytest + 점검 도구 + 서버 점검(`server_smoke.py`)으로 통과 여부를 정함 | 에이전트에 서버 실행 권한 주기 |
| `release.py` | release stage: CHANGELOG 커밋, `v0.N` 태그, zip 아카이브 | 배포 |
| `probe_deliverable.py` | 결과물(Flask 앱)을 서버 없이 시험하는 스크립트. 결과물의 가상환경에서 실행한다(sglab 이 import 하지 않음) | |
| `server.py` | `serve`: 로컬 전용 HTTP(읽기 API, 대시보드·실행 화면, `--control` 일 때 POST). Host·Origin·토큰·본문 크기 검사 | 외부 노출, 인증 |
| `ui.py` | 대시보드·실행 화면 HTML(JS 없음, 모든 값 이스케이프) | 요청 처리 |
| `jobs.py` | 웹 UI 의 실행 관리: `run` 하위 프로세스 시작·게이트 응답(이어하기)·한 번에 하나 | 권한·작업 폴더 변경 |
| `runs.py` | `sglab runs`: 실행 기록 폴더를 읽어 실행별 상태·비용·경로·루프·검토 결과를 요약(읽기 전용) | 기록 쓰기, 실행 |
| `executor.py` | `AgentExecutor`: 프롬프트·스키마 구성, 게이트 응답(사전 지정 포함), decide 호출, 호출·게이트 응답 기록과 이어하기용 재생(`load_replay`), 작업 폴더 검사 | 프로세스 실행(agent.py), 순회(runtime.py) |
| `diagnostics.py` | `Diagnostic`(심각도, 코드, 메시지, 파일, 위치, SPEC 절)과 `OfsParseError` | |
| `cli.py`, `__main__.py` | 명령줄. 콘솔 출력을 UTF-8 로 맞춘다 | |
| `ofs_schemas/` | 업스트림 스키마 원본 사본. **수정 금지** | |

## 핵심 자료구조

- `Resource(kind, name, path, data, body)`: 읽은 파일 하나. `kind` 는 `factory`, `worker` 등. `body` 는 Markdown 본문.
- `FactoryTree(root, resources, diagnostics)`: 로더의 결과. `of_kind()` 로 종류별 조회, `.factory` 로 루트 팩토리.
- `Diagnostic(severity, code, message, file, pointer, line, spec)`: 검증 결과 하나. `format()`, `to_dict()`, `sort_key()`.
- `ValidationResult(tree, diagnostics)`: `count(severity)` 와 `ok`.

## 설계 결정

### 스키마 `$id` 주입

OFS 스키마에는 `$id` 가 없고 상대 `$ref` 를 쓴다. `schema_validate.py` 가 **메모리에서만** 가짜
`$id`(`https://sglab.invalid/ofs/0.2.0/<파일>`)를 붙여 `referencing` 레지스트리에 등록한다.
스키마 파일 자체는 바꾸지 않는다.

### 스키마와 불변식의 분담

스키마가 잡는 것은 `invariants.py` 에서 다시 검사하지 않는다(같은 문제가 두 번 보고되는 것을 막는다).
스키마가 표현할 수 없는 것(파일 사이 참조, 개수, 도달성)만 불변식이 맡는다.

### 공유 컴포넌트는 "확인 불가"로 다룬다

`warp/...` 같은 공유 참조나 blueprint `extends` 는 해석하지 않는다. 이때 foreman 개수나 stage 존재는
**확인할 수 없는 것**이므로 error 가 아니라 `*-unverified` / `inv.shared-unresolved` 경고로 낮춘다.

### 파싱 실패는 파일 간 검사를 막는다

읽지 못한 파일은 트리에서 빠진다. 그대로 불변식을 돌리면 "blueprint 없음" 같은 거짓 오류가 연쇄로 생긴다.
그래서 `parse.` 오류가 하나라도 있으면 3단계를 건너뛰고 `inv.skipped-parse-errors`(info)로 알린다.

### 스펙 밖 검사는 `ext`

스펙에 없는 검사(예: `bp.stage-dead-end`, `inv.schedule-name-duplicate`)는 `spec="ext"` 로 표시하고
보통 warning 으로 둔다. 스펙이 모호한 곳의 해석은 [decisions.md](decisions.md) 에 기록한다.

## 테스트 지도

| 파일 | 대상 |
|---|---|
| `tests/test_parse.py` | YAML·frontmatter 파싱, 중복 키, 정규화 |
| `tests/test_loader.py` | 디렉터리 발견, layout 진단 |
| `tests/test_schema.py` | 스키마 검증 |
| `tests/test_blueprint.py` | blueprint 그래프 |
| `tests/test_invariants.py` | 파일 사이 규칙 |
| `tests/test_cascade.py` | 파싱 실패가 연쇄 오류를 만들지 않음 |
| `tests/test_cli.py` | 출력, 종료 코드, JSON |
| `tests/test_explore.py` | 탐색 모드(경로 열거, 순환, 막다른 stage, 중첩 scope, `explore` CLI) |
| `tests/test_deliverable.py` | 산출물 git 저장소화(실제 git) |
| `tests/test_verify_release.py` | verify·release 와 결정적 stage(재생 포함) |
| `tests/test_safety.py` | 운영 안전(비용 상한, 재시도, verify 상한, 게이트 시간 제한, CLI 옵션) |
| `tests/test_jobs.py` | 실행 관리(가짜 launcher, 실제 하위 프로세스 + 가짜 claude) |
| `tests/test_web.py` | 대시보드·웹 UI·POST 보안·JSON 제어 |
| `tests/test_server.py` | 읽기 API(경로, 보안, HTTP) |
| `tests/test_runs.py` | 실행 기록 요약(`runs`, 중단된 기록, 이어하기 비용) |
| `tests/test_runtime.py` | 미니 런타임(시나리오, 전이·게이트·상한, 중첩 scope, `simulate` CLI) |
| `tests/test_agent.py` | `claude -p` 명령 구성과 호출(가짜 claude `tests/fixtures/fake_claude.py`) |
| `tests/test_resume.py` | 이어하기(`run --resume`, 기록 재생, `meta.json`, 팩토리 지문, Ctrl+C) |
| `tests/test_run.py` | 에이전트 실행(전체 흐름, 게이트, 실패 상태, `run` CLI). 실제 claude 는 부르지 않는다 |
| `tests/test_broken_examples.py` | `tests/fixtures/broken/*` 가 기대 코드를 낸다 |
| `tests/helpers.py`, `conftest.py` | `memo_app`, `factory_copy` 픽스처와 `mutate_yaml`, `mutate_md`, `edit_text`, `codes` |

테스트는 보통 `factory_copy`(임시 폴더로 복사한 memo-app)를 일부러 고장 내고 기대 코드를 확인하는 방식이다.

## 새 규칙 추가하기

1. **어느 단계 규칙인지 정한다.**
   - 한 파일의 형식 → 스키마 소관(스키마는 고치지 않는다. 모호하면 [decisions.md](decisions.md) 에 기록)
   - 파일 사이 참조, 개수, 이름 유일성 → `invariants.py`
   - stage 그래프 → `blueprint.py`
2. **실패하는 테스트를 먼저 쓴다.** `factory_copy` 를 고장 내고 `codes(factory_copy, "error")` 로 확인한다.
3. 규칙을 구현한다. `ctx.error/warning/info(code, message, file, pointer, spec)`.
   스펙 근거가 있으면 절 번호를, 없으면 `ext`.
4. **정상 샘플이 계속 0건인지** 확인한다: `uv run sglab validate templates/memo-app`.
5. 고장 샘플이 필요하면 `tools/materialize_broken.py` 의 `CASES` 에 추가하고 다시 실행한다.
6. [diagnostics.md](diagnostics.md) 와 `CHANGELOG.md` 를 갱신한다.

## 의존성

| 패키지 | 용도 |
|---|---|
| `ruamel.yaml` | YAML 1.2 파싱, 중복 키 거부(`typ="safe"`, 순수 파이썬) |
| `jsonschema` | Draft 2020-12 검증 (`referencing` 로 `$ref` 해결) |
| `pytest` (dev) | 테스트 |
| `hatchling` | 빌드 |

## 범위 밖 (아직 하지 않음)

지정 폴더 배포·테스트·삭제, 웹 대시보드. 범위를 넓히기 전에 먼저 정한다.
blueprint 시뮬레이터(`runtime.py`), 모든 경로 분석(`explore.py`), 에이전트 실행(`agent.py`, `executor.py`)은 구현했다.
격리가 없으므로 에이전트는 사용자 계정 권한으로 돈다([D29](decisions.md#d29-안전-장치와-그-한계)).
