# 진단 코드 사전

`sglab validate` 가 내는 코드의 뜻과 해결 방법이다. 코드는 **접두사**로 단계를 알 수 있다.

| 접두사 | 단계 | 모듈 |
|---|---|---|
| `layout.` | 디렉터리 구조 | `loader.py` |
| `parse.` | 파일 읽기와 형식 | `parse.py`, `loader.py` |
| `schema.` | 파일 하나의 JSON Schema 검증 | `schema_validate.py` |
| `inv.` | 파일 사이 규칙(불변식) | `invariants.py`, `context.py`, `validate.py` |
| `bp.` | blueprint 그래프 | `blueprint.py` |

표의 **심각도**는 error(E), warning(W), info(I). **근거**의 `ext` 는 스펙 밖 sglab 자체 검사다.
각 진단의 SPEC 절 번호는 실제 출력에 `[§n]` 으로 표시된다.

> 이 표는 소스(`ctx.error/warning/info` 호출)에서 정리했다. 코드를 추가·변경하면 여기도 고친다.

## layout.* — 디렉터리 구조

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `layout.missing-factory-yaml` | E | 루트에 `factory.yaml` 이 없다 | 올바른 루트를 지정하거나 파일을 만든다 |
| `layout.unexpected-file` | W | 스펙의 레이아웃과 다르다(디렉터리여야 할 곳의 파일, 이름 형식 위반, `tasks/` 안의 비 `.yaml` 등) | 위치를 옮기거나 지운다. 문서는 `docs/` 로 |
| `layout.missing-file` | W | 폴더에 있어야 할 파일이 없다(예: `workers/x/` 안에 `worker.md`, benchmark 폴더 안에 `suite.yaml`) | 파일을 만들거나 폴더를 지운다 |
| `layout.symlink-skipped` | W | 심볼릭 링크라 건너뛰었다 | 실제 파일로 바꾼다 |
| `layout.routers-unsupported` | I | `routers/` 는 스키마가 없어 검증하지 않는다 | 조치 불필요 |

## parse.* — 읽기와 형식

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `parse.duplicate-key` | E | 같은 매핑에 같은 키가 두 번 있다(SPEC §3) | 메시지의 키와 줄 번호를 보고 하나를 지운다 |
| `parse.yaml-syntax` | E | YAML 문법 오류 | 들여쓰기, 따옴표, 콜론을 확인한다 |
| `parse.not-a-mapping` | E | 문서의 최상위가 매핑이 아니다 | 최상위를 `키: 값` 형태로 바꾼다 |
| `parse.non-string-key` | E | 키가 문자열이 아니다 | 따옴표로 감싼다 |
| `parse.frontmatter-open` | E | Markdown 첫 줄이 `---` 가 아니다 | 첫 줄에 `---` 를 둔다 |
| `parse.frontmatter-close` | E | frontmatter 를 닫는 `---` 가 없다 | 메타데이터 뒤에 `---` 를 둔다 |
| `parse.encoding` | E | UTF-8 이 아니다 | UTF-8 로 다시 저장한다 |
| `parse.unreadable` | E | 파일을 읽을 수 없다(권한, 잠금) | 파일 권한과 다른 프로그램의 잠금을 확인한다 |

파싱에 실패한 파일은 트리에서 빠지며, 그 경우 파일 간 검사는 건너뛴다(`inv.skipped-parse-errors`).

## schema.* — 파일 단위 스키마

코드는 `schema.<JSON Schema 키워드>` 형태다. 자주 보는 것:

| 코드 | 뜻 | 해결 |
|---|---|---|
| `schema.additionalProperties` | 허용되지 않은 키 | 철자를 고치거나 `x-` 접두사를 쓴다 |
| `schema.required` | 필수 키 누락 | 메시지가 말하는 키를 추가한다 |
| `schema.const` | 고정 값이 아니다(예: `schemaVersion`) | `"0.2.0"` 으로 맞춘다. Warp 예제의 `v1alpha1` 이 여기에 걸린다 |
| `schema.enum` | 허용 목록에 없는 값 | 허용 값을 스키마에서 확인한다 |
| `schema.type` | 타입이 다르다 | 문자열, 배열, 매핑 등 기대 타입으로 맞춘다 |
| `schema.pattern` | 정규식에 맞지 않는다(예: cron) | 형식을 고친다 |
| `schema.anyOf` / `schema.oneOf` | 여러 형태 중 어느 것에도 맞지 않는다 | 메시지 끝의 가장 가까운 원인을 본다 |

정확한 규칙은 `src/sglab/ofs_schemas/` 의 스키마다. 스키마가 잡는 규칙은 `inv.` 에서 다시 검사하지 않는다.

## inv.* — 파일 사이 규칙

### factory

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `inv.forge-ambiguous` | E | `codeForges` 가 2개 이상인데 repository 에 `codeForge` 가 없다 | 해당 repository 에 `codeForge` 를 지정한다 |
| `inv.forge-not-listed` | W | repository 의 `codeForge` 가 `codeForges` 목록에 없다(스펙이 정하지 않은 경우) | 목록에 추가하거나 값을 고친다 |
| `inv.required-repo-undeclared` | E | `requiredRepos` 가 `repositories` 에 선언되지 않았다 | 선언하거나 참조를 고친다 |
| `inv.required-repo-ambiguous` | E | 같은 저장소가 여러 forge 에 선언되어 있다 | `requiredRepos` 에 `codeForge` 를 지정한다 |
| `inv.import-alias-reserved` | E | import 별칭이 예약어다(`warp`, `team`) | 다른 별칭을 쓴다 |
| `inv.import-alias-space` | E | 별칭에 공백이 있다 | 공백을 없앤다 |
| `inv.import-alias-undefined` | E | 정의되지 않은 별칭을 참조한다 | import 를 추가하거나 참조를 고친다 |
| `inv.ref-unknown` | E | 존재하지 않는 로컬 컴포넌트를 참조한다 | 이름 철자와 폴더를 확인한다 |
| `inv.shared-unresolved` | W | 공유 컴포넌트(`warp/...`)는 해석하지 않아 확인할 수 없다 | 알려진 한계. 의도한 것이면 무시한다 |

### worker

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `inv.foreman-count` | E | 유효한 foreman 이 정확히 1명이 아니다(SPEC §5.2) | `workerRole: foreman` 을 하나만 둔다 |
| `inv.foreman-unverified` | W | 공유 컴포넌트 때문에 foreman 을 확인할 수 없다 | 로컬 worker 로 foreman 을 둔다 |
| `inv.no-workers` | E | worker 가 하나도 없다 | `workers/` 에 만든다 |
| `inv.spawnable-with-blueprint` | E | blueprint 가 있는데 worker 에 `spawnableBy` 를 선언했다(그래프가 관계를 결정) | `spawnableBy` 를 지운다 |
| `inv.spawnable-unknown` | E | `spawnableBy` 가 `workers/` 에 없는 worker 를 가리킨다 | 이름을 고친다 |

### automation

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `inv.stage-requires-blueprint` | E | `stage` 를 지정했는데 blueprint 가 없다 | blueprint 를 정의하거나 `stage` 를 지운다 |
| `inv.stage-unknown` | E | 없는 stage 를 가리킨다 | stage 이름을 고친다 |
| `inv.stage-unverified` | W | blueprint 가 `extends` 라 stage 를 확인할 수 없다 | 알려진 한계 |
| `inv.schedule-name-missing` | E | `name` 이 없는 인라인 schedule 이 2개 이상이다(1개까지만 생략 가능) | 이름을 추가한다 |
| `inv.schedule-name-duplicate` | W (ext) | 같은 이름의 schedule 이 여럿이다 | 이름을 유일하게 한다 |

### webhook

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `inv.webhook-header-invalid` | E | 올바른 HTTP 헤더 이름이 아니다 | 헤더 이름 규칙에 맞춘다 |
| `inv.webhook-header-credential` | E | 자격 증명성 헤더를 쓴다(authorization, cookie, x-api-key 등) | 비밀은 이름으로 참조한다 |

### scorer

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `inv.scorer-name-duplicate` | E | scorer 이름이 겹친다 | 이름을 유일하게 한다 |
| `inv.scorer-body-empty` | E | 본문(프롬프트)이 비었다 | 평가 지침을 쓴다 |
| `inv.scorer-label-duplicate` | E | label `value` 가 겹친다 | 유일하게 한다 |
| `inv.scorer-no-passing-label` | E | 합격 label 이 없다 | 높은 점수의 label 을 추가한다 |
| `inv.scorer-no-failing-label` | E | 불합격 label 이 없다 | 낮은 점수의 label 을 추가한다 |

### benchmark

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `inv.suite-name-duplicate` | E | suite 이름이 겹친다 | 유일하게 한다 |
| `inv.suite-task-missing-file` | E | suite 가 나열한 task 파일이 없다 | 파일을 만들거나 목록을 고친다 |
| `inv.suite-task-unlisted` | E | `tasks/<slug>.yaml` 이 `suite.yaml` 의 `tasks` 에 없다(정확히 한 번 있어야 함) | 목록에 추가하거나 파일을 지운다 |
| `inv.suite-config-worker-unknown` | E | 설정이 없는 worker 를 가리킨다 | worker 이름을 고친다 |
| `inv.suite-config-name-duplicate` | E | 설정 이름이 겹친다 | 유일하게 한다 |

### 검증 파이프라인

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `inv.skipped-parse-errors` | I (ext) | 파싱 실패가 있어 파일 간 검사를 건너뛰었다 | `parse.` 오류를 먼저 고친다 |

## bp.* — blueprint 그래프

| 코드 | 심각도 | 뜻 | 해결 |
|---|---|---|---|
| `bp.root-worker-not-foreman` | E | blueprint 최상위 worker 가 foreman 이 아니다 | foreman 을 지정한다 |
| `bp.root-worker-unverified` | W | 공유 컴포넌트 때문에 확인할 수 없다 | 알려진 한계 |
| `bp.stage-name-duplicate` | E | stage 이름이 겹친다 | 유일하게 한다 |
| `bp.edge-unknown-target` | E | `to` 가 없는 stage 를 가리킨다 | 철자를 고친다 |
| `bp.start-to-end` | E | `start.to` 가 `end` 를 가리킨다(허용되지 않음) | 최소 한 stage 를 거치게 한다 |
| `bp.end-unreachable` | E | `end` 에 도달할 수 없다 | 종료로 이어지는 경로를 만든다 |
| `bp.prompt-file-missing` | E | `prompt.file` 이 없다 | 파일을 만들거나 경로를 고친다 |
| `bp.prompt-file-outside-root` | E | 프롬프트 경로가 팩토리 밖이다 | 팩토리 안으로 옮긴다 |
| `bp.foreman-in-nested-scope` | E | 루트 foreman 을 중첩 scope 의 worker 나 stage 에 배치했다 | 루트 foreman 은 최상위 scope 에만 둔다 |
| `bp.worker-containment-cycle` | E | worker 포함 관계가 순환한다 | 순환을 끊는다 |
| `bp.stage-disconnected` | I | `start` 에서 도달할 수 없는 stage. 스펙은 허용한다(automation 의 stage 지정이나 benchmark 로만 진입) | 의도한 것이면 조치 불필요 |
| `bp.stage-dead-end` | W (ext) | 그 stage 에서는 `end` 로 갈 수 없다(순환에 갇힘, 스펙 밖 검사) | `end` 로 이어지는 전이를 추가한다 |

메시지의 정확한 문구와 `pointer`(문서 안 위치)는 실행 결과를 본다. 이 표는 의미 안내이고 문구는 바뀔 수 있다.

## 새 코드를 추가할 때

1. `tests/` 에 실패하는 테스트를 먼저 쓴다.
2. 스펙에 근거가 있으면 `spec` 에 절 번호를, 없으면 `ext` 를 쓰고 보통 warning 으로 둔다.
3. 이 문서에 한 줄 추가하고 `CHANGELOG.md` 를 갱신한다.
