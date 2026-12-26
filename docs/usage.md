# 사용법

모든 명령은 프로젝트 루트(`sglab/`)에서 실행한다. 명령은 세 가지다: `validate`(검증), `simulate`(시나리오·정책대로 blueprint 따라가기), `explore`(모든 경로 분석).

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
uv run sglab simulate <팩토리 루트> [--scenario <시나리오.yaml>] [--policy first|last|loop] [--max-steps N] [--format text|json]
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

종료 상태는 `completed`, `stuck`(고를 항목 없음), `invalid-choice`(후보 밖), `step-limit`, `unsupported`(공유 blueprint `extends`)다.
종료 코드는 `completed` 면 0, 그 밖은 1, 입력 오류(시나리오 형식, 팩토리 검증 오류, `--scenario`·`--policy` 둘 다 없음, `--max-steps` 가 1 미만)는 2.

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


## explore: 모든 경로 분석

```
uv run sglab explore <팩토리 루트> [--limit N] [--format text|json]
```

시나리오 없이 blueprint 를 상태 그래프로 보고 전체를 분석한다([D25](decisions.md#d25-탐색-모드)). 모든 간선이 가능하다고 가정한다.

```
탐색 결과 — 도달 가능한 stage 5개

완료 경로 3개:
  1. triage → spec → implement → review → handoff
  ...
순환 2개 (시나리오·정책으로 돌릴 때 상한이 필요):
  - implement ⇄ review  [end 로 나갈 수 있음]
  - spec → spec  [end 로 나갈 수 있음]

막다른 stage: 없음
start 에서 도달할 수 없는 stage: 없음
```

| 항목 | 뜻 |
|---|---|
| 완료 경로 | 같은 지점을 두 번 지나지 않는 start→end 경로. 중첩 scope 의 안쪽 stage 는 `handoff/a` 처럼 표시. `--limit` 을 넘으면 "일부만 표시" |
| 순환 | 서로 되돌아올 수 있는 stage 묶음. 개정 루프는 정상 설계이므로 실패가 아니다. `탈출 불가`면 막다른 stage 와 함께 나온다 |
| 막다른 stage | 도달할 수 있지만 end 로 갈 수 없는 stage |
| 도달할 수 없는 stage | start 에서 닿지 않는 stage(스펙은 허용) |

종료 코드: end 에 도달할 수 있고 막다른 stage 가 없으면 0, 아니면 1, 입력 오류(검증 오류가 있는 팩토리, `--limit` 이 1 미만)는 2.
정책 모드가 "이 경로에서 순환한다"를 보여 준다면, 탐색 모드는 "어떤 경로에도 순환이 없다/있다"를 보여 준다. 반면 `when` 의 참거짓은 모르므로 **실제로 일어날지는 알 수 없다**.

## run: 에이전트로 실제 실행

```
uv run sglab run <팩토리 루트> (--request "<요청>" | --request-file <파일>) [--workdir workspace] [--stage-timeout 900]
                 [--permission-mode acceptEdits|plan] [--model <모델>] [--max-steps 50] [--log-dir .sglab-run]
                 [--gate-answer 게이트=응답 ...] [--resume 기록폴더|latest] [--format text|json] [--yes]
```

요청 하나를 blueprint 끝까지 **실제 에이전트(Claude Code CLI)** 로 실행한다. **비용이 들고, 격리가 없어 사용자 계정 권한으로 돈다.**
규칙은 [decisions.md](decisions.md) 의 D26~D54 이다.

| 인자·옵션 | 뜻 |
|---|---|
| `--request`, `--request-file` | 처리할 요청(둘 중 하나, 비어 있으면 거부) |
| `--workdir` | 에이전트의 작업 폴더(기본 `workspace`, git 제외). 팩토리 정의와 겹치거나 파일 시스템 루트면 거부 |
| `--stage-timeout` | stage 한 번의 제한 시간(초, 기본 900). 넘으면 프로세스 트리를 종료하고 `agent-timeout` |
| `--permission-mode` | `acceptEdits`(기본, 작업 폴더 편집 자동 허용) 또는 `plan`(읽기 전용으로 돌려 봄) |
| `--model` | 에이전트 모델. 생략하면 CLI 기본값 |
| `--max-steps` | 전체 방문 상한(기본 50). `spec → spec` 개정 루프를 끊는 장치다 |
| `--max-cost` | 누적 비용 상한(달러, 기본 없음). 다음 호출 전에 상한에 닿으면 `cost-limit` 로 멈춘다. 이어하기에서 올릴 수 있다([D41](decisions.md#d41-운영-안전-비용-상한-재시도-verify-실패-상한-게이트-응답-시간)) |
| `--retries` | `agent-error`·`agent-timeout` 을 다시 시도하는 횟수(기본 0, 재시도도 비용이 든다) |
| `--max-verify-failures` | verify 가 이만큼 실패하면 `verify-failed` 로 멈춘다(기본 3) |
| `--max-review-rounds` | 리뷰가 수정 요청을 이만큼 하면 `review-limit` 로 멈춘다(기본 4, [D58](decisions.md#d58-막힘-처리-리뷰-순환-상한과-막힘-게이트)). 에이전트가 막혔다고 보고하면 `blocked` 게이트로 사람에게 묻는다: `--gate-answer "blocked=<지시>"`(지시), `blocked=approved`(그대로 재시도), `blocked=abort`(중단) |
| `--gate-timeout` | 터미널 게이트 응답을 기다리는 시간(초, 기본 무제한). 지나면 `gate-pending` 으로 멈춘다 |
| `--log-dir` | 실행 기록 폴더(기본 `.sglab-run`, git 제외). 실행마다 `YYYYMMDD-HHMMSS/` 를 만든다 |
| `--gate-answer` | 게이트 응답을 미리 지정(`schema_signoff=approved`). 반복 가능, 같은 게이트는 방문 순서대로 소비, 없거나 소진되면 사람에게 묻는다. 비대화형 실행에 쓴다. JSON 결과의 `gateAnswers` 에 남는다 |
| `--resume` | 멈춘 실행을 이어한다(`기록폴더` 경로 또는 `latest`). 아래 "이어하기" 참고 |
| `--yes` | 실행 전 확인을 건너뛴다. 비대화형(파이프 등)에서는 필수 |

동작:

- 시작 전에 팩토리·작업 폴더·권한 모드·한도(비용 상한 없음)를 보여 주고 `[y/N]` 을 묻는다.
- stage 마다 `claude -p` 를 한 번 실행한다. worker 역할별로 도구가 다르다(implement: 편집 + `uv run pytest*`·`uv sync*`, spec: 편집, review: 읽기 + `uv run pytest*` 만([D32](decisions.md#d32-리뷰어의-테스트-실행과-수정-요청-기준)), 그 외 읽기 전용).
- 분기는 에이전트가 고른다. 게이트는 터미널에서 `응답>` 으로 묻고, 입력이 없으면 `gate-pending` 으로 멈춘다.
- 진행 상황과 호출별 비용은 stderr, 결과 경로와 총 비용은 stdout 에 나온다. 호출별 프롬프트·응답·거부된 도구 호출은 기록 폴더의 `NN-<stage>-<work|decide>.json`, 전체 결과는 `run.json` 이다.
- 종료 상태: `completed` 외에 `agent-error`, `agent-timeout`, `agent-not-found`, `gate-pending`, `invalid-choice`, `max-steps` 등. 종료 코드는 `completed` 만 0, 그 밖의 종료는 1, 입력 오류는 2, Ctrl+C 로 끊으면 130.
- JSON 출력은 `simulate` 와 같은 모양에 `root`, `logDir`, `request`, `run`(`totalCostUsd`, `agentCalls`)이 더해지고 각 step 에 `run`(요약·비용·소요·턴·거부된 호출)이 붙는다.

이어하기(`--resume`, [D31](decisions.md#d31-이어하기)):

```
uv run sglab run factory --resume latest --gate-answer schema_signoff=approved --max-steps 20
```

- `gate-pending`, 타임아웃, 오류, `max-steps`, Ctrl+C 로 멈춘 실행을 같은 기록 폴더에서 이어한다. 처음부터 다시 걸으면서 기록된 결과는 다시 실행하지 않고(`↺` 로 표시), 기록이 끝나는 곳부터 실제로 실행한다. 오류로 끝난 호출은 다시 실행한다.
- 요청·작업 폴더·모델·권한 모드·타임아웃은 처음 값을 쓴다(`--request` 와는 함께 못 쓴다). `--max-steps` 는 처음 값을 쓰지 않으므로 상한에 걸려 멈췄다면 더 큰 값을 준다(재생된 방문도 센다).
- 멈춘 게이트를 `--gate-answer` 로 바로 답할 수 있다. 이전 실행에서 이미 답한 게이트는 다시 묻지 않는다.
- 이미 완료된 실행, 다른 팩토리 루트, `meta.json` 이 없는 이전 버전의 기록은 거부한다(종료 코드 2). 팩토리 정의가 바뀌었으면 경고하고, 기록과 경로가 어긋나면 `resume-mismatch` 로 멈춘다.
- 결과의 `run` 에는 누적 비용(`totalCostUsd`)과 함께 `replayedCalls`, `newCostUsd`(이번에 새로 쓴 비용)가 붙는다.

알아 둘 것: 먼저 `--max-steps 1 --model claude-haiku-5-5` 로 작게 시험해 본다. 작업 폴더 안의 파일은 에이전트가 지울 수도 있다(`acceptEdits`).

산출물(작업 폴더)과 릴리즈([D36](decisions.md#d36-산출물의-git-저장소화), [D37](decisions.md#d37-verifyrelease-stage-결정적-실행)):

- 작업 폴더는 git 저장소로 다룬다(없으면 `git init`). 완료한 실행은 변경을 커밋하고 `run/<기록 id>` 태그를 붙이며 결과 JSON 의 `deliverable` 에 `commit`, `tag`, `base`, `changedFiles` 가 나온다. git 이 없으면 경고만 하고 계속한다.
- 운영 팩토리의 blueprint 는 `review → verify → release_approval → release → handoff` 이다. `verify` 는 에이전트 없이 `uv run pytest` 와 점검 도구를 돌려 실패하면 implement 로 돌아간다. `release_approval` 의 게이트 `release_signoff` 에서 사람이 `approved` 로 응답하면 `release` 가 `CHANGELOG.md` 갱신 커밋, `v0.N` 태그, zip 아카이브(`<기록 폴더>/release/`)를 만든다. 다른 응답이면 릴리즈 없이 handoff 로 간다. 미리 답하려면 `--gate-answer release_signoff=approved`.

## settings: 에이전트 프로필(claude 말고 다른 서버로 돌리기)

`run` 이 어떤 에이전트·모델·서버를 쓰는지는 프로필로 정한다. 설정은 `.sglab/settings.json`(git 제외)에 저장되고, **키 값은 저장하지 않는다** — 키를 담은 환경 변수의 **이름**만 적는다(결정 D52).

```powershell
uv run sglab settings detect                      # 이 PC 의 코딩 에이전트(claude·opencode)
$env:FREELLMAPI_KEY = "..."                       # 키는 환경 변수로(서버·터미널을 연 쪽에서)
uv run sglab settings set freellm --model claude-sonnet-4-5 `
  --base-url http://127.0.0.1:31415/v1 --api-key-env FREELLMAPI_KEY --cost-mode free
uv run sglab settings test freellm                # 모델 수·월 사용량(잔여량은 서버가 상한을 줄 때만)
uv run sglab settings use freellm                 # 이후 실행의 기본 프로필
uv run sglab run factory --request "..." --profile freellm
```

- 웹 화면은 `/settings`(프로필 표, 추가·수정·사용·삭제, 연결 시험). 변경은 `serve --control` 에서만 된다.
- `--cost-mode free` 는 무료 모델용이다. claude 가 보고하는 정가 환산 금액은 청구되지 않으므로 금액을 0 으로 기록하고 참고값(`listCostUsd`)으로만 남긴다.
- 주소를 쓰는 프로필은 프롬프트와 작업 폴더의 내용이 그 서버로 전송된다. 실행 확인 문구에 목적지가 나온다.
- 이어하기는 처음 실행의 프로필을 쓴다. 실행할 수 있는 백엔드는 `claude`(Claude Code) 와 `opencode` 두 가지이며 하나를 골라 쓴다. 다른 에이전트는 감지하지 않는다(D54).
- **opencode 로 돌리기(D53):**
  ```powershell
  # 호환 서버를 직접 제공자로 쓴다(사용자 전역 opencode 설정과 격리). 모델은 서버의 모델 id
  uv run sglab settings set oc-free --backend opencode --model auto `
    --base-url http://127.0.0.1:31415/v1 --api-key-env FREELLMAPI_KEY --cost-mode free
  # 이미 opencode 에 설정해 둔 제공자·모델을 그대로 쓴다(`제공자/모델`)
  uv run sglab settings set oc-mine --backend opencode --model freellmapi/auto --cost-mode free
  uv run sglab run factory --request "..." --profile oc-free
  ```
  권한은 sglab 이 건다(작업 폴더 밖 접근·허용 목록 밖 셸 명령 차단). 원격 opencode 서버(`--server`)는 지원하지 않는다.

## runs: 실행 기록 요약

```
uv run sglab runs [--log-dir .sglab-run] [--limit 20] [--format text|json]
```

`run` 이 남긴 기록 폴더를 읽어 실행마다 상태, 비용, 호출 수, 방문 경로, 루프 수, 검토 결과(`review` 를 떠날 때 고른 대상), 요청을 한눈에 보여 준다([D33](decisions.md#d33-실행-기록-요약sglab-runs)). 파일은 읽기만 한다. 끝까지 가지 못한 실행은 상태가 `incomplete` 이고 로그 파일로 짐작한 값을 보인다. `--format json` 의 키는 `id`, `logDir`, `request`, `status`, `path`, `loops`, `verdicts`, `calls`, `cost`, `replayed`, `newCost`, `startedAt`, `model` 이다.

기록 정리: `uv run sglab runs --prune --keep 5` 는 최근 5개를 뺀 지울 후보만 보여 주고, `--yes` 를 붙여야 지운다. 끝나지 않은(이어할 수 있는) 기록은 `--include-incomplete` 가 없으면 남긴다([D35](decisions.md#d35-결과물-점검-도구와-기록-정리)).

결과물 점검(서버를 띄우지 않는다): `uv run --project workspace python src/sglab/probe_deliverable.py workspace`. 500 이나 예외가 있으면 종료 코드 1. verify stage 는 여기에 더해 sglab 이 서버를 임시 DB 로 잠깐 띄워 GET 경로의 5xx 를 본다(`서버 점검`, D62).

## release-cancel: 최신 릴리즈 취소

```
uv run sglab release-cancel --workdir workspace [--yes]
```

결과물 저장소의 **최신** 릴리즈를 취소한다: 되돌림 커밋(`git revert`)을 만들고 태그는 `canceled/<버전>` 으로 옮긴다(기록은 남고 같은 버전 번호는 다시 쓸 수 있다, [D60](decisions.md)). `--yes` 가 없으면 확인을 묻는다.

## serve: 대시보드, 읽기 전용 API, 웹 UI

```
uv run sglab serve [--log-dir .sglab-run] [--port 3944]                 # 대시보드 + 읽기 전용 API
uv run sglab serve --control [--factory factory] [--workdir workspace]   # + 웹에서 실행·게이트 응답·이어하기
                   [--preview-port 4000] [--model ...] [--stage-timeout 900] [--max-steps 50] [--max-cost USD] [--retries N] [--max-verify-failures N]
```

브라우저에서 `http://127.0.0.1:3944/` 를 연다([D39](decisions.md#d39-대시보드)). `--control` 이면 새 요청 입력, 게이트 응답, 이어하기 버튼이 생긴다([D40](decisions.md#d40-웹-ui와-실행-제어)).

**키보드:** 화면 어디서나 `?` 로 단축키 도움말을 연다(`a` 승인, `r` 수정 요청, `n` 다음 게이트, `j`/`k` 단계 이동, `/` 새 요청, 입력칸에서 `Ctrl+Enter` 제출). JS 는 `/static/keys.js` 한 파일이며 서버로 아무것도 보내지 않는다([D55](decisions.md#d55-키보드-단축키와-작은-js)).
**에이전트가 사용자 계정 권한으로 작업 폴더에서 실행되고 비용이 든다**(격리 없음). 작업 폴더·팩토리·모델·타임아웃은 시작 인자로만 정하고 웹에서는 바꿀 수 없으며, 권한 모드는 항상 `acceptEdits` 이다. 한 번에 하나만 실행하고 나머지는 대기열에서 기다린다([D42](decisions.md#d42-웹-요청-대기열), 서버를 다시 켜도 유지, 대시보드에서 취소). `serve --control` 의 `--max-cost`·`--retries`·`--max-verify-failures` 는 서버가 띄우는 모든 실행에 걸린다.

`--control` 없이는 읽기 전용이라 POST 는 403 이다. JSON 으로 제어하려면 `POST /api/runs {"request": "..."}`, `/api/runs/<id>/gate {"answer": "approved"}`, `/api/runs/<id>/resume` 에 `X-Sglab-Token` 헤더가 필요하다(토큰은 대시보드의 폼에만 나온다).
`run --run-id <이름>` 으로 기록 폴더 이름을 정할 수 있다(웹이 쓴다).

**결과물 미리보기([D44](decisions.md#d44-결과물-미리보기와-포트)):** 대시보드의 "결과물 미리보기" 에서 `--control` 일 때 "결과물 서버 시작" 을 누르면 작업 폴더의 결과물(Flask 앱)이 `http://127.0.0.1:4000/` 에 열리고(`--preview-port` 로 변경), "결과물 열기" 링크가 새 창으로 연다. 끝내기 버튼이나 서버 종료로 끝난다. 격리는 하지 않는다([D43](decisions.md#d43-격리하지-않는다)).

**결과물(프로젝트, [D69](decisions.md)):** `--workdir workspace` 아래의 `workspace/<이름>/` 이 결과물 하나다. 대시보드 "결과물" 패널에서 이름을 정해 만들고 고르면, 요청·미리보기·릴리즈 취소가 그 결과물을 따른다. 결과물 서버가 켜져 있으면 전환할 수 없다. 작업 폴더 자체가 결과물이면(옛 방식) 결과물 하나로 동작한다.

**변경 보기([D70](decisions.md)):** 실행 상세와 릴리즈 게이트에 "변경 내용 — N개 파일" 과 "변경 보기 →" 가 뜬다. 게이트 대기 중이면 기준 커밋과 작업 폴더(커밋 전)를, 끝난 실행이면 기준 커밋과 결과 커밋을 비교한다(`/runs/<id>/changes`, `GET /api/runs/<id>/changes`). 큰 diff 는 잘라 보이고 그렇다고 밝힌다.

**확인 시나리오([D71](decisions.md)):** spec stage 가 `SPEC.md` 에 ```` ```sglab-checks ```` JSON 블록으로 요구를 시험하는 시나리오를 쓴다. verify 가 서버 점검의 임시 서버에서 돌려 "확인 시나리오" 로 보고하고 실패는 verify 실패다. 스펙 게이트에서 해석 목록과 함께 읽고 고친다. 형식은 `src/sglab/scenarios.py` 머리말과 `factory/stages/spec.md` 의 예시를 본다.

**릴리즈 취소·미리보기 종류:** 릴리즈 표에서 최신 릴리즈만 "취소" 할 수 있다(확인 체크 필요, 실행 중에는 거절, [D64](decisions.md)). CLI 결과물은 서버 대신 인자·표준입력을 넣어 한 번 실행해 보는 미리보기를 쓴다([D63](decisions.md)). 릴리즈 게이트에서는 `approved patch|minor` 로 버전 증가 폭을 고른다([D60](decisions.md)).

### 읽기 전용 API

```
uv run sglab serve [--log-dir .sglab-run] [--port 3944]
```

실행 기록을 JSON 으로 읽는 **로컬 전용** API 이다([D38](decisions.md#d38-읽기-전용-상태-apisglab-serve)). GET 만 받고 `127.0.0.1` 에만 묶이며 다른 `Host` 는 403 이다.

| 경로 | 내용 |
|---|---|
| `/api/health` | `{"ok": true}` |
| `/api/runs?limit=N` | 실행 목록(최신 먼저, `runs --format json` 과 같은 키 + `commit`, `tag`, `release`) |
| `/api/runs/<id>` | `run`(요약), `meta`, `steps`, `logs`(기록 파일 이름) |
| `/api/runs/<id>/logs/<파일>` | 호출·게이트 기록 하나 |
| `/api/gates` | 응답을 기다리며 멈춘 게이트(`runId`, `gate`, `stage`, 이어하기 명령) |
| `/api/releases` | 릴리즈 목록(`version`, `runId`, `commit`, `archive`) |
| `/api/preview` | 결과물 미리보기 상태(`state`, `port`, `url`, `message`, `canStart`, `kind`) |
| `/api/metrics` | 운영 지표(최근 실행의 성공률·비용·반려 수 등)와 알림([D61](decisions.md)) |

## simulate·explore 의 JSON 출력

두 명령 모두 `--format json` 으로 기계가 읽는 출력을 낸다(`validate` 와 같은 방식). 기본은 `text` 다.
**키 이름은 공개 계약**이므로 바꾸려면 이 절과 `CHANGELOG.md` 를 함께 고친다. 키는 camelCase, 한글은 그대로(비이스케이프) 출력한다.
종료 코드는 텍스트 모드와 같고, 입력 오류(종료 코드 2)는 **JSON 이 아니라 stderr 문장**이며 stdout 은 비어 있다.

`simulate`:

```json
{
  "root": "C:\\Cloud Files\\sglab\\factory",
  "status": "step-limit",
  "message": "3단계를 넘어서 멈췄습니다(순환이 끝나지 않음). 반복된 stage: spec×2.",
  "steps": [
    {"stage": "triage", "worker": "triager", "scope": [], "isScope": false, "gates": {}, "chosen": "spec"}
  ]
}
```

| 키 | 뜻 |
|---|---|
| `status` | `completed` `stuck` `invalid-choice` `step-limit` `unsupported` |
| `message` | 멈춘 사유. `completed` 면 빈 문자열 |
| `steps[].scope` | 이 stage 를 감싼 중첩 scope stage 들(바깥부터). 루트면 `[]` |
| `steps[].isScope` | 안쪽 `stages` 를 가진 중첩 scope stage 인가 |
| `steps[].gates` | 이 방문에서 받은 게이트 응답(`{게이트: 응답}`). 없으면 `{}` |
| `steps[].chosen` | 이 stage 를 떠나며 고른 대상(`end` 포함). 고르기 전에 멈췄으면 `null` |

`explore`:

```json
{
  "root": "...", "ok": true, "canComplete": true, "truncated": false, "reachableStages": 5,
  "paths": [["triage", "handoff"]],
  "loops": [{"stages": ["spec"], "escapable": true}],
  "traps": [], "unreachable": [], "unsupported": []
}
```

| 키 | 뜻 |
|---|---|
| `ok` | end 에 도달할 수 있고 막다른 stage 가 없다(종료 코드 0 의 조건) |
| `canComplete` | start 에서 end 에 도달할 수 있는가 |
| `truncated` | 완료 경로 나열이 `--limit` 에서 멈췄는가(판정과 순환 분석은 영향 없음) |
| `paths` | 완료 경로. 중첩 scope 의 안쪽 stage 는 `handoff/a` 처럼 표시 |
| `loops[].stages` | 서로 되돌아올 수 있는 stage 묶음. 순서가 아니라 집합으로 읽는다 |
| `loops[].escapable` | 그 안에서 end 로 나갈 수 있는가 |
| `traps` · `unreachable` · `unsupported` | 막다른 stage · start 에서 닿지 않는 stage · 공유 blueprint(`extends`)라 분석하지 못한 stage |

PowerShell 에서는 `uv run sglab explore factory --format json | ConvertFrom-Json` 으로 바로 객체가 된다.

## 종료 코드

| 코드 | 뜻 |
|---|---|
| 0 | 오류 없음 (`--strict` 이면 경고도 없음) |
| 1 | 검증 오류 발견 (`--strict` 이면 경고 포함) |
| 2 | 검증을 수행하지 못함 (경로가 디렉터리가 아님 등). 사유는 stderr |

`validate` 기준이다. `simulate`, `explore` 의 종료 코드는 위 절을, `run` 의 종료 코드는 `run` 절을 본다.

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
