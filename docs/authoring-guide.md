# 팩토리 작성 가이드

내 팩토리를 만들 때 **무엇을 어디에 둘지** 정리한다. 형식의 세부(허용 필드)는 스키마가 정답이다:
`src/sglab/ofs_schemas/*.json`. 기준 샘플은 `templates/memo-app/` 이다.

## 1. 어디에 만드나

| 목적 | 위치 |
|---|---|
| 새 팩토리의 출발점 | `templates/memo-app` 을 복사해서 시작한다. `templates/` 의 팩토리는 **기준점**이라 직접 고치지 않는다 |
| 내가 실제로 운영할 팩토리 | `factory/` (생성함. `templates/memo-app` 을 복사해 시작해 메모 앱 프로젝트용으로 고쳤다). **sglab 은 프로젝트를 하나만 운영**하므로 `factory/` 자체가 팩토리 루트이고 `factory/factory.yaml` 이 바로 있다. `templates/` 를 복사해 만들고 이후 `templates/` 와는 독립적으로 고친다 |
| 일회성 실험 | 스크래치 폴더. 저장소에 넣지 않는다 |

가장 쉬운 시작: `templates/memo-app` 을 복사해 이름을 바꾸고, 하나씩 고치며 `sglab validate` 를 돌린다.

## 2. 팩토리 디렉터리 레이아웃

로더가 아래 이름을 **그대로** 찾는다. 이름을 바꾸면 발견되지 않는다.

```
<팩토리 루트>/
├─ factory.yaml                      필수, 정확히 1개
├─ workers/<이름>/worker.md          worker 하나당 폴더 하나
├─ automations/<이름>/automation.md
├─ runners/<이름>.yaml
├─ webhooks/<이름>.yaml
├─ scorers/<이름>/scorer.md
├─ benchmarks/<이름>/suite.yaml
│            └─ tasks/<task>.yaml
├─ skills/<이름>/SKILL.md            하위 폴더도 탐색
├─ imports/<이름>.yaml               .yaml, .yml 허용
└─ stages/<이름>.md                  관례상 폴더. blueprint 가 경로로 참조
```

규칙:

- worker, automation, scorer 는 **폴더 이름이 곧 이름**이다.
- 위 목록에 없는 파일을 이 폴더들에 두면 `layout.unexpected-file` 경고가 난다. 설명 문서는 `docs/` 에 둔다.
- 심볼릭 링크는 건너뛴다(`layout.symlink-skipped`).
- `routers/` 는 스펙에 이름만 있고 스키마가 없어 검증하지 않는다(info).
- 파일은 UTF-8. BOM 과 CRLF 는 허용된다.

## 3. 파일 형식

### YAML 파일 (`factory.yaml`, runners, webhooks, suite, task, imports)

- 최상위는 매핑 하나.
- **중복 키 금지.**
- 알 수 없는 키 금지. 확장은 `x-` 로 시작하는 키만.
- 키는 문자열이어야 한다. 날짜처럼 보이는 값은 ISO 문자열로 읽는다.

### Markdown 파일 (`worker.md`, `automation.md`, `scorer.md`, `SKILL.md`, stage 프롬프트)

```
---
(YAML 매핑: 메타데이터)
---
(본문: 프롬프트로 쓰이는 자연어)
```

- 첫 줄이 `---`, 메타데이터 뒤에 닫는 `---` 가 있어야 한다. 아니면 `parse.frontmatter-open` / `parse.frontmatter-close`.
- 본문은 그대로 보존한다. 비어 있어도 되지만 scorer 는 본문이 비면 오류다(`inv.scorer-body-empty`).

## 4. 반드시 지킬 약속

### factory.yaml

| 항목 | 규칙 |
|---|---|
| `schemaVersion` | `"0.2.0"` (따옴표로 문자열) |
| foreman | 유효한 worker 중 **정확히 1명**이 `workerRole: foreman`, blueprint 의 최상위 `worker:` 도 그 foreman |
| blueprint | `worker`, `start.to`, `stages` 가 있고, stage 이름은 유일해야 한다 |
| 전이 | `to` 가 가리키는 stage 가 존재해야 한다. `end` 는 예약된 종료 지점 |
| 도달성 | `start` 에서 출발해 **`end` 에 도달할 수 있어야** 한다. `start.to` 가 곧바로 `end` 이면 안 된다 |
| 프롬프트 파일 | `prompt.file` 은 존재해야 하고 팩토리 루트 밖을 가리키면 안 된다 |
| 저장소 | worker·automation 의 `requiredRepos` 가 가리키는 저장소는 `factory.yaml` 의 `repositories` 에 선언되어 있어야 한다. `codeForges` 가 2개 이상이면 repository 마다 `codeForge` 를 지정한다 |
| 비밀 | **이름만** 적는다(`secrets: [NAME]`). 값은 어떤 파일에도 쓰지 않는다 |

### 이름을 서로 맞춰야 하는 곳

| 가리키는 쪽 | 가리켜지는 쪽 |
|---|---|
| blueprint stage 의 `worker` | `workers/<이름>/` |
| automation 의 `stage` | blueprint 의 stage (blueprint 가 있어야 함) |
| scorer 의 `stages`, `workers` | blueprint 의 stage, `workers/` |
| suite 의 task 목록 | `tasks/` 안 파일 (목록과 파일이 서로 일치해야 한다) |
| suite 설정의 worker | `workers/` |
| worker, automation, scorer 의 `runner`, `workerDefaults`·`scorerDefaults` 의 `runner` | `runners/` |

### scorer

- label 에는 합격(점수가 높은)과 불합격(낮은) 값이 모두 있어야 한다.
- label `value` 는 중복되면 안 된다.
- 이름이 다른 scorer 와 겹치면 안 된다.

### webhook

- 요청 헤더 이름은 올바른 HTTP 헤더여야 한다.
- 자격 증명성 헤더(authorization, cookie, x-api-key 등)에 값을 직접 넣을 수 없다. 비밀은 이름으로 참조한다.

## 5. 작업 순서 권장

1. `factory.yaml` 에 이름, 저장소, blueprint 뼈대를 쓴다.
2. foreman 포함 worker 를 만든다(폴더 이름 = worker 이름).
3. stage 를 하나씩 추가하고 **매번** 검증한다. 오류가 한 번에 한두 개일 때 원인을 찾기 쉽다.
4. 프롬프트 파일(`stages/*.md`)을 채운다.
5. 필요하면 automation, runner, scorer, benchmark 를 추가한다.

```powershell
uv run sglab validate <내 팩토리>        # 매번
uv run sglab validate <내 팩토리> --strict   # 마무리할 때: 경고도 정리
uv run sglab explore <내 팩토리>            # 흐름 점검: 막다른 stage, 순환, 도달 불가 stage
```

## 6. 자주 하는 실수

| 증상 | 원인 | 코드 |
|---|---|---|
| foreman 이 0명 또는 2명 | `workerRole: foreman` 개수 | `inv.foreman-count` |
| blueprint 최상위 worker 가 foreman 이 아님 | `blueprint.worker` 오류 | `bp.root-worker-not-foreman` |
| 오타로 없는 stage 를 가리킴 | `to:` 철자 | `bp.edge-unknown-target` |
| 끝에 갈 수 없음 | 모든 경로가 순환하거나 막다른 길 | `bp.end-unreachable` |
| 키를 잘못 씀 | 철자나 스펙에 없는 필드 | `schema.additionalProperties` |
| 같은 키가 두 번 | 복사 후 붙여넣기 실수 | `parse.duplicate-key` |
| 프롬프트 파일을 못 찾음 | 경로나 파일명 | `bp.prompt-file-missing` |

모든 코드의 뜻은 [diagnostics.md](diagnostics.md) 에 있다.

## 7. 샘플을 고쳤다면

`templates/memo-app` 을 고치면 고장 샘플이 어긋날 수 있다. 항상 다음을 실행한다.

```powershell
uv run python tools/materialize_broken.py
uv run pytest -q
```

`tests/fixtures/broken/` 은 자동 생성물이므로 손으로 고치지 않는다.
