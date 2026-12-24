# 튜토리얼: 팩토리를 검증하고 일부러 고장 내 보기

약 20분. 끝나면 다음을 할 수 있다.

- 팩토리 디렉터리를 읽고 구조를 설명한다.
- `sglab validate` 로 검증하고 출력을 해석한다.
- 오류를 직접 만들고, 진단 코드를 보고 고친다.

모든 명령은 프로젝트 루트(`sglab/`)의 PowerShell 에서 실행한다. 사전 지식은 [README.md](README.md) 의 용어 표만 읽으면 충분하다.

## 1단계: 준비

```powershell
uv sync
uv run pytest -q
```

마지막 줄이 `passed` 로 끝나면 준비 완료다(Windows 에서는 1개가 skip 된다. 정상이다).

## 2단계: 정상 샘플 검증

```powershell
uv run sglab validate templates/memo-app
```

기대 출력:

```
오류 0, 경고 0, 정보 0  — ...\templates\memo-app
```

종료 코드도 확인한다.

```powershell
$LASTEXITCODE        # 0
```

`templates/memo-app` 은 **언제나 진단 0건**이어야 하는 기준 샘플이다.

## 3단계: 샘플 구조 읽기

```
templates/memo-app/
├─ factory.yaml                 팩토리 설정 + blueprint
├─ workers/                     foreman, triager, spec-writer, implementer, reviewer
├─ stages/                      stage 별 프롬프트 (blueprint 가 경로로 참조)
├─ automations/                 이벤트로 팩토리를 시작하는 규칙 2개
├─ runners/windows-local.yaml   실행 환경
├─ scorers/                     채점기
├─ benchmarks/                  suite 와 task
├─ webhooks/ci-status.yaml
└─ skills/flask-sqlite-testing/SKILL.md
```

[templates/memo-app/factory.yaml](../templates/memo-app/factory.yaml) 를 열어 `blueprint:` 절을 읽어 본다.
흐름은 다음과 같다.

```
start → triage ─┬→ spec ─┬→ implement → review ─┬→ handoff → end
                │        └→ (spec 반복)         └→ implement (수정 필요)
                ├→ implement
                └→ handoff
```

- 각 stage 는 `worker:` 로 담당자를 지정한다. 이름은 `workers/<이름>/` 폴더와 같아야 한다.
- `to:` 의 `when:` 은 자연어 조건이다. 검증기는 조건의 **의미**가 아니라 **가리키는 stage 가 존재하는지**만 본다.
- `spec` stage 의 `gates` 는 사람 승인 지점이다.

## 4단계: 연습용 복사본 만들기

원본은 건드리지 않는다. 복사본에서 실습한다.

```powershell
$work = "$env:TEMP\sglab-practice"
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item templates\memo-app $work -Recurse
uv run sglab validate $work        # 복사본도 오류 0
```

## 5단계: 실험 1 — 알 수 없는 키

OFS 는 알 수 없는 키를 허용하지 않는다(확장은 `x-` 접두사만).
`$work\factory.yaml` 맨 아래에 한 줄을 추가한다.

```powershell
Add-Content "$work\factory.yaml" "bogus: 1"
uv run sglab validate $work
```

`schema.additionalProperties` 오류가 나오고, `x-` 접두사 힌트가 함께 보인다. 종료 코드는 1이다.

고치는 방법 두 가지를 모두 해 본다.

- 줄을 지운다 → 다시 0건.
- `bogus` 를 `x-bogus` 로 바꾼다 → 0건. 확장 키는 허용된다.

## 6단계: 실험 2 — 존재하지 않는 stage 를 가리키기

`$work\factory.yaml` 에서 `implement` stage 의 `to: review` 를 `to: reviw` 로 바꾼다(오타).

```powershell
(Get-Content "$work\factory.yaml" -Raw -Encoding UTF8).Replace("to: review`n", "to: reviw`n") |
  Set-Content "$work\factory.yaml" -Encoding UTF8 -NoNewline
uv run sglab validate $work
```

`bp.edge-unknown-target` 오류가 나온다. 메시지가 가리키는 stage 이름과 위치(`/blueprint/stages/implement/to`)를 읽는다.

오류 하나 외에 경고 2건(`bp.stage-dead-end`, 스펙 밖 `[ext]` 검사)도 같이 나온다.
`implement` 에서 `review` 로 가는 길이 끊기자 `implement` 와 `spec` 이 `end` 에 도달할 수 없게 되었기 때문이다.
**오류 하나가 경고를 더 만들 수 있다.** 항상 오류부터 고친다. `reviw` 를 `review` 로 되돌리면 경고도 함께 사라진다.
에디터로 직접 고쳐도 된다.

> 파일이 CRLF 로 저장되어 있으면 위 치환이 먹지 않을 수 있다. 그때는 에디터로 고치면 된다.

## 7단계: 실험 3 — 중복 키와 연쇄 오류 방지

YAML 에서 같은 키를 두 번 쓰면 거부해야 한다(SPEC §3). `$work\factory.yaml` 첫 줄 위에 `name: other-name` 을 한 줄 추가한다
(이미 `name:` 이 있으므로 중복이 된다).

```powershell
$text = Get-Content "$work\factory.yaml" -Raw -Encoding UTF8
Set-Content "$work\factory.yaml" ("name: other-name`n" + $text) -Encoding UTF8 -NoNewline
uv run sglab validate $work -v
```

`parse.duplicate-key` **1건만** 오류로 나오고, `inv.skipped-parse-errors`(info)가 함께 나온다.
파일을 읽지 못했으므로 파일 간 검사를 건너뛴 것이다. 읽지 못한 파일 때문에 "blueprint 없음" 같은
거짓 오류가 여러 개 나오지 않게 하는 동작이다. 첫 줄을 지우면 정상으로 돌아온다.

## 8단계: 미리 만들어 둔 고장 샘플 보기

`tests/fixtures/broken/` 에는 결함을 하나씩 넣은 예제 10개가 있다. 폴더마다 `EXPECT.txt` 첫 줄에 기대 진단 코드가 있다.

```powershell
Get-Content tests\fixtures\broken\two-foremen\EXPECT.txt
uv run sglab validate tests\fixtures\broken\two-foremen
```

기대한 코드가 실제로 나오는지 대조해 보고, 나머지 9개도 같은 방식으로 돌려 본다.
각 코드의 뜻은 [diagnostics.md](diagnostics.md) 에 있다.

## 9단계: 출력 형식과 --strict

```powershell
uv run sglab validate templates\memo-app --format json
uv run sglab validate $work --strict
```

경고만 있는 팩토리는 기본으로는 통과(0)지만 `--strict` 에서는 실패(1)한다.
예: worker 에 `extends: warp/core/task-worker@^1` 같은 공유 참조를 넣으면 `inv.shared-unresolved` 경고가 나온다.
경고가 필요한 이유와 규칙은 [usage.md](usage.md) 의 심각도 절을 본다.

## 10단계: 정리

```powershell
Remove-Item $work -Recurse -Force
```

## 다음 단계

- 내 팩토리를 만들려면 [authoring-guide.md](authoring-guide.md).
- 진단 코드를 찾아보려면 [diagnostics.md](diagnostics.md).
- 검증기 소스를 읽으려면 [architecture.md](architecture.md).
- 직접 검사 규칙을 추가해 보는 과제: [architecture.md](architecture.md) 의 "새 규칙 추가하기".
