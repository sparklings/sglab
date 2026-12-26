# AGENTS.md

sglab 에서 작업하는 에이전트와 사람을 위한 안내.

## 목적과 범위

**목표(2026-12-26 수정):** OFS(Open Factory Spec) v0.2.0 을 기반으로 **sglab 이라는 소프트웨어 팩토리를 구현**한다(요청 → 결과물 → 실행·테스트·릴리즈, 대시보드·웹 UI 포함). 학습은 목적이 아니라 부산물이다. 현재 범위는 파서 + 검증기(P0)와, 에이전트 없이 blueprint 를 따라가는 미니 런타임(`simulate`, `explore`), 그리고 Claude Code CLI 로 stage 를 실행하는 `run` 이다.
대시보드, 컨테이너/VM 환경은 보류 상태이므로 범위를 넓히기 전에 사용자에게 먼저 묻는다.

## 명령

```powershell
uv sync
uv run pytest -q
uv run sglab validate templates/memo-app
uv run sglab validate factory               # 운영 팩토리
uv run sglab simulate factory --scenario tests/fixtures/scenarios/factory-revise.yaml   # 시나리오대로 따라가기
uv run sglab simulate factory --policy loop --max-steps 8   # 시나리오 없이 순환 시험
uv run sglab runs                           # 실행 기록 요약(--prune 정리)
uv run sglab release-cancel --workdir W     # 결과물의 최신 릴리즈 취소(되돌림 커밋, 태그는 canceled/ 로)
uv run sglab serve [--control]               # 대시보드·읽기 API(로컬 전용). --control 이면 웹에서 실행(비용 발생)
uv run sglab explore factory                # 모든 경로·순환·막다른 stage 분석
uv run sglab settings list|detect|test|use|set|remove   # 에이전트 프로필(claude, opencode, 호환 서버). 키 값은 저장하지 않는다
uv run sglab run factory --request "..."    # 에이전트 실행(비용 발생, 사용자 계정 권한). 테스트에서는 절대 실제 claude 를 부르지 않는다
uv run python tools/materialize_broken.py   # tests/fixtures/broken 재생성
```

## 규칙

- **언어:** 식별자는 영어, 주석·docstring·문서는 한국어. OFS 용어(worker, blueprint 등)는 원문 유지.
- **테스트 먼저:** 새 규칙은 실패하는 테스트부터 쓴다. 정상 샘플(`templates/memo-app`)은 항상 진단 0건이어야 한다.
- **스키마 사본 수정 금지:** `src/sglab/ofs_schemas/*.json` 은 원본이다. 스펙이 모호하면 코드로 덮어쓰지 말고
  `docs/decisions.md` 에 결정을 기록한다.
- **스키마와 불변식 분담:** 스키마가 이미 잡는 규칙은 `invariants.py` 에서 다시 검사하지 않는다(중복 보고 방지).
- **스펙 밖 검사:** 스펙에 없는 검사는 진단의 `spec` 을 `ext` 로 표시하고 보통 `warning` 으로 둔다.
- **런타임 의미:** 스펙이 정하지 않은 실행 의미(전이 선택, 게이트, 상한 등)는 코드로 덮어쓰지 말고 `docs/decisions.md`(D19~D25, 에이전트 실행은 D26~D69)에 기록한다. `simulate`·`explore` 는 에이전트를 실행하지 않는다. 테스트는 가짜 claude(`tests/fixtures/fake_claude.py`)만 쓴다.
- **줄바꿈:** LF 로 통일한다(`.gitattributes`). `src/sglab/ofs_schemas/` 의 CRLF 사본은 수정 금지 규칙에 따라 그대로 둔다.
- **샘플 변경 시:** `templates/memo-app` 을 고치면 `tools/materialize_broken.py` 를 다시 실행한다.
- 비밀 값은 어떤 파일에도 쓰지 않는다(OFS 는 비밀의 **이름**만 적는다).

## 브랜치·원격

- 원격 `origin` = https://github.com/sparklings/sglab
- **모든 commit·push 는 `develop` 에서 한다.** 릴리즈 브랜치(main/master)에는 릴리즈된 버전만 담으며, 거기로 합치거나 push 하기 전에는 사용자에게 먼저 묻는다.

## 환경 주의

- Windows 네이티브, 격리 없음. 프로젝트 폴더는 `C:\Cloud Files\sglab` 이다(OneDrive 밖).
- 이 노트북에서 `uv sync` 가 하드링크 오류(os error 396)나 "다른 프로세스가 사용 중"(os error 32)으로 실패하면 `uv sync --no-cache` 로 설치한다. `pyproject.toml` 의 `link-mode = "copy"` 는 이 때문에 설정했다.
- `run` 의 권한 모드(`acceptEdits`), 타임아웃(stage 당 900초), 작업 폴더(`workspace/`)는 D29 에 정했다. 이를 느슨하게 바꾸기 전에 사용자에게 먼저 묻는다
  (격리가 없으므로 에이전트는 사용자 계정 권한으로 돈다).

## 구조

`parse.py`(형식) → `loader.py`(트리) → `schema_validate.py`(파일 단위) → `invariants.py` + `blueprint.py`(파일 사이).
진입점은 `validate.py`, CLI 는 `cli.py`. 그 위에 미니 런타임이 있다: `runtime.py`(simulate, 시나리오·정책) 와 `explore.py`(모든 경로 분석). 그 위에 `agent.py`(`claude -p` 호출·명령 구성)·`opencode.py`(opencode 호출, `backends.py` 가 이름으로 고른다)와 `executor.py`(프롬프트·게이트·기록)가 `runtime.simulate` 에 실행기로 꽂힌다(`sglab run`). 어떤 에이전트·서버로 돌릴지는 `settings.py` 프로필(키는 환경 변수 **이름**만)이 정한다. 모두 검증을 통과한 팩토리만 다룬다. 자세한 표는 README 참고.
