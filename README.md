# sglab

Open Factory Spec(OFS) v0.2.0 을 기반으로 한 **소프트웨어 팩토리 sglab** 입니다. 요청 하나가 결과물이 되고, 그 결과물을 실행·테스트·릴리즈하는 환경을 만드는 것이 목표입니다.
범위는 OFS 팩토리 디렉터리를 읽고 검증하는 **파서 + 검증기**(P0), blueprint 를 따라가 보는 **미니 런타임**(`simulate`, `explore`), 그리고 Claude Code CLI·opencode 등으로 stage 를 실제 실행하는 **에이전트 실행**(`run`)입니다.

- 기준 명세: <https://github.com/warpdotdev/open-factory-spec> (MIT, 커밋 `131a6e0`)
- 환경: Windows 네이티브, Python 3.14(uv), 격리 없음(신뢰하는 코드 전제, 사용자 계정 권한)
- `validate` 는 파일 트리가 스펙에 맞는지 확인하고, `simulate` 는 시나리오대로 blueprint 를 따라가 보며(에이전트 없음),
  `explore` 는 모든 경로·순환·막다른 stage 를 분석하고, **`run` 은 에이전트를 실제로 실행합니다**(비용이 들고, 격리가 없어 사용자 계정 권한으로 돕니다).

진행 계획과 층별 성숙도는 [todo.md](todo.md) 에 있습니다.

## 대시보드 시작하고 확인하기

처음이면 `uv sync` 를 한 번 한 뒤, 프로젝트 폴더에서 서버를 띄운다.

```powershell
cd "C:\Cloud Files\sglab"
uv run sglab serve --control      # 웹에서 실행까지 하려면(비용 발생). 보기만 하려면 --control 을 뺀다
```

| 무엇 | 주소 | 설명 |
|---|---|---|
| 대시보드·웹 UI | <http://127.0.0.1:3944/> | 실행 목록·비용·게이트·릴리즈·대기열. `--control` 이면 새 요청 입력, 게이트 응답, 이어하기 |
| 결과물(workspace) | <http://127.0.0.1:4000/> | 대시보드의 **결과물 미리보기 → 결과물 서버 시작** 을 누른 뒤 **결과물 열기 ↗** (새 창) |
| 상태 API | <http://127.0.0.1:3944/api/runs> | JSON. `/api/preview`, `/api/gates`, `/api/releases`, `/api/queue`, `/api/metrics` 도 있다 |

- 끝내기: 서버를 띄운 터미널에서 `Ctrl+C`. 이때 sglab 이 띄운 결과물 서버도 같이 끝난다.
- 포트가 이미 쓰이면 `--port 3945`(대시보드), `--preview-port 4001`(결과물)로 바꾼다.
- 결과물 서버는 코드가 바뀌어도 자동으로 다시 시작되지 않는다. **끝내기 → 시작** 을 누른다.
- 화면이 안 열리면: 터미널에 "서버를 열지 못했습니다" 가 있는지 보고, `uv run sglab serve` 가 프로젝트 폴더에서 실행됐는지 확인한다.
- `--control` 은 에이전트를 사용자 계정 권한으로 `workspace/` 에서 실행한다(격리 없음). 요청 하나의 비용은 모델·요청 크기에 따라 달라서(sonnet 실측 약 $0.7~1.2, 정가 기준 추정) `--max-cost` 로 상한을 둔다. 자세한 내용은 [docs/usage.md](docs/usage.md) 의 serve 절.

## 빠른 시작

```powershell
uv sync                                        # 가상환경과 의존성 설치
uv run pytest -q                               # 테스트
uv run sglab validate templates/memo-app        # 정상 샘플: 오류 0
uv run sglab validate tests/fixtures/broken/two-foremen   # 깨진 샘플: 오류 1, 종료 코드 1
uv run sglab validate <경로> --format json     # 기계가 읽는 출력
uv run sglab validate <경로> --strict -v       # 경고도 실패로, 정보도 표시
uv run sglab simulate factory --scenario tests/fixtures/scenarios/factory-revise.yaml   # blueprint 따라가기
uv run sglab simulate factory --policy loop --max-steps 8   # 시나리오 없이 순환 시험(step-limit 로 멈춤)
uv run sglab explore factory                    # 모든 경로·순환·막다른 stage 분석
uv run sglab serve                               # 대시보드 + 읽기 전용 API(http://127.0.0.1:3944/, 결과물 미리보기는 4000)
uv run sglab serve --control                     # + 웹에서 요청 입력·게이트 응답·이어하기(비용 발생, 격리 없음)
uv run sglab runs                                # 실행 기록 요약(경로·비용·루프·검토 결과)
uv run sglab explore factory --format json      # simulate 도 같다. 기계가 읽는 출력
```

종료 코드(`validate`): `0` 통과 · `1` 검증 오류(`--strict`면 경고 포함) · `2` 검증을 수행하지 못함.
`simulate`·`explore` 는 `0` 끝에 도달 · `1` 도달하지 못함 또는 막다른 stage · `2` 입력 오류. 자세한 것은 [docs/usage.md](docs/usage.md).

## 문서

| 문서 | 내용 |
|---|---|
| [docs/README.md](docs/README.md) | 문서 지도, 프로젝트와 OFS 개요, 용어, 결정 사항 |
| [docs/tutorial.md](docs/tutorial.md) | 따라 하는 튜토리얼 (검증, 고장 내 보기, 고치기, simulate·explore) |
| [docs/usage.md](docs/usage.md) | `validate`·`simulate`·`explore` 명령 옵션, 종료 코드, JSON 출력 |
| [docs/authoring-guide.md](docs/authoring-guide.md) | 팩토리 폴더 배치와 작성 규칙 |
| [docs/diagnostics.md](docs/diagnostics.md) | 진단 코드 사전 |
| [docs/architecture.md](docs/architecture.md) | 검증기·미니 런타임 구조와 새 규칙 추가 방법 |
| [docs/decisions.md](docs/decisions.md) | 스펙이 모호해서 내린 해석과 결정 |
| [docs/scope.md](docs/scope.md) | 하지 않는 것, 보류한 결정, 범위 밖 항목 |

## 검증 단계

| 단계 | 모듈 | 하는 일 | 진단 코드 접두 |
|---|---|---|---|
| 1. 파싱 | `parse.py`, `loader.py` | YAML과 frontmatter 읽기, **중복 키 거부**, 디렉터리 구조 발견, 심볼릭 링크 건너뛰기 | `parse.`, `layout.` |
| 2. 스키마 | `schema_validate.py` | 파일 하나씩 OFS JSON Schema(2020-12) 검증 | `schema.` |
| 3. 불변식 | `invariants.py`, `context.py` | SPEC §5의 **파일 사이** 규칙(foreman 1명, 참조 존재, 이름 유일성 …) | `inv.` |
| 4. Blueprint | `blueprint.py` | stage 이름 유일성, `end` 도달성, 워커 포함 관계 순환, prompt 파일 | `bp.` |

진단은 `error`(실패) · `warning` · `info`로 나뉘고, 스펙 밖 확장 검사에는 `[ext]` 표시가 붙습니다.

## 미니 런타임

검증을 통과한 팩토리의 blueprint 를 따라갑니다(`runtime.py`, `explore.py`). `simulate`·`explore` 는 에이전트를 실행하지 않습니다. 실행 의미는 [docs/decisions.md](docs/decisions.md) 의 D19~D25 에 기록했습니다.

| 명령 | 하는 일 |
|---|---|
| `sglab simulate --scenario <파일>` | 시나리오가 정한 분기·게이트 응답대로 한 경로를 따라가 방문 경로를 출력. 중첩 scope 지원 |
| `sglab simulate --policy first\|last\|loop` | 시나리오가 없는 분기를 정책이 대신 고름. `loop` 는 순환을 상한까지 돌려 봄 |
| `sglab explore` | 시나리오 없이 모든 완료 경로, 순환, 막다른 stage, 도달 불가 stage 를 분석 |
| `sglab run --request "..."` | stage 마다 `claude -p` 를 실행해 blueprint 를 끝까지 진행. 작업 폴더는 `workspace/`. 멈추면 `--resume latest` 로 이어하기. 결정 D26~D32 |

## 디렉터리

```
src/sglab/                파서·검증기·미니 런타임 소스
  ofs_schemas/            OFS 원본 스키마 사본(수정 금지, 출처는 SOURCE.md)
templates/memo-app/       기준 팩토리. 복사해서 쓴다(Flask+SQLite 메모 앱)
factory/                  운영 팩토리(templates/memo-app 을 복사해 메모 앱용으로 고침)
tests/                    pytest
  fixtures/broken/        결함을 하나씩 주입한 고장 팩토리 10개 (EXPECT.txt 에 기대 진단 코드)
  fixtures/scenarios/     simulate 용 시나리오 예제
tools/                    tests/fixtures/broken 생성 스크립트
workspace/                sglab 으로 개발하는 코드가 생기는 곳 (git 제외)
docs/                     사용 문서와 결정 기록 (docs/README.md 에 색인)
```

줄바꿈은 LF 로 통일했습니다(`.gitattributes`, `.editorconfig`, `.vscode/settings.json`).

고장 팩토리를 고치거나 추가하려면 `tools/materialize_broken.py`의 `CASES`를 수정하고
`uv run python tools/materialize_broken.py` 로 다시 만듭니다.

## 알려진 한계

- 공유 컴포넌트(`warp/…`, `imports/`)는 해석하지 않고 `inv.shared-unresolved` 경고로 알립니다.
- 통과는 "OFS v0.2.0 형식에 맞는다"는 뜻이며 Warp Factories(`schemaVersion: v1alpha1`)에서 그대로 실행된다는 뜻이 아닙니다.
- 프로젝트 폴더는 `C:\Cloud Files\sglab`(OneDrive 밖)입니다. 이 노트북에서 `uv sync` 가 하드링크 오류(os error 396)나 "다른 프로세스가 사용 중"(os error 32)으로 실패하면 `uv sync --no-cache` 로 설치하세요. `pyproject.toml` 에 `link-mode = "copy"` 를 설정해 두었습니다.

## 다음 단계 (아직 하지 않음)

지정 폴더 배포·테스트·삭제, Flask 대시보드. (Claude Code CLI 연동은 `run` 으로 구현했습니다. 권한 모드·타임아웃·작업 폴더는 [D29](docs/decisions.md#d29-안전-장치와-그-한계)에 정했습니다.)
