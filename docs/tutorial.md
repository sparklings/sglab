# 튜토리얼: 팩토리를 검증하고, 고장 내 보고, 따라가 보기

약 40분. 끝나면 다음을 할 수 있다.

- 팩토리 디렉터리를 읽고 구조를 설명한다.
- `sglab validate` 로 검증하고 출력을 해석한다.
- 오류를 직접 만들고, 진단 코드를 보고 고친다.
- `sglab simulate` 로 blueprint 를 시나리오대로 따라가 보고, 멈추는 경우를 읽는다.
- `sglab explore` 로 모든 경로·순환·막다른 stage 를 분석하고, `validate` 와의 차이를 설명한다.

1~9단계는 검증, 10~12단계는 blueprint 를 따라가 보는 미니 런타임이다(에이전트는 실행하지 않는다).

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

## 10단계: simulate — 시나리오대로 blueprint 따라가기

지금까지는 파일이 **맞는지**만 봤다. 이제 blueprint 를 **따라가 본다**. 에이전트는 실행하지 않는다.
`when` 이 자연어라서 기계가 어느 분기가 참인지 모르므로, 분기는 **시나리오 파일**이 미리 정한다.

```powershell
Get-Content tests\fixtures\scenarios\memo-app-revise.yaml
uv run sglab simulate templates\memo-app --scenario tests\fixtures\scenarios\memo-app-revise.yaml
```

기대 출력(8단계, 종료 코드 0):

```
  1. triage (triager)  -> spec
  2. spec (spec-writer)  [gate schema_signoff=revise]  -> spec
  3. spec (spec-writer)  [gate schema_signoff=approved]  -> implement
  4. implement (implementer)  -> review
  5. review (reviewer)  -> implement
  6. implement (implementer)  -> review
  7. review (reviewer)  -> handoff
  8. handoff (foreman)  -> end
상태: completed
```

시나리오의 목록은 stage 를 **떠날 때마다 앞에서부터 하나씩** 소비된다. `spec: [spec, implement]` 는 "처음엔 스펙을 고치고(`revise`), 다음엔 구현으로 간다"는 뜻이다.
`to` 가 문자열인 stage(`implement`)는 시나리오에 적지 않아도 된다.

**멈추는 경우를 일부러 만들어 본다.** 임시 시나리오로 `review` 의 선택을 빼 본다.

```powershell
$s = "$env:TEMP\sglab-scn.yaml"
Set-Content $s "transitions:`n  triage: [implement]`n" -Encoding UTF8
uv run sglab simulate templates\memo-app --scenario $s
$LASTEXITCODE        # 1
```

`상태: stuck` 과 함께 "`review` 에서 다음 stage 를 고를 시나리오 항목이 없습니다(후보: implement, handoff)" 가 나온다.
후보에 없는 선택(`triage: [review]`)을 적으면 `invalid-choice` 다. 종료 상태 전체는 [usage.md](usage.md) 의 simulate 절에 있다.

## 11단계: 정책으로 순환 시험하기

시나리오를 쓰지 않고, 비어 있는 분기를 **정책**이 대신 고르게 한다.

```powershell
uv run sglab simulate templates\memo-app --policy last
uv run sglab simulate templates\memo-app --policy loop --max-steps 8
```

- `--policy last` 는 항상 마지막 후보를 골라 `triage → handoff → end` 로 바로 끝난다(종료 코드 0).
- `--policy loop` 는 **이미 지난 stage 로 되돌아가는 간선**을 우선한다. `spec` 이 자기 자신으로 돌아가는 수정 루프에 갇혀
  `상태: step-limit … 반복된 stage: spec×7` 로 멈춘다(종료 코드 1).

OFS 스펙에는 순환을 끝내는 장치가 없다. 이 팩토리의 `spec → spec`(수정) 간선에도 횟수 제한이 없다는 점을 눈으로 확인한 것이다.
단, 정책은 **한 가지 경로**만 본다. "순환이 없다"를 증명하지는 못한다.

## 12단계: explore — 모든 경로 분석, 그리고 validate 와의 차이

```powershell
uv run sglab explore templates\memo-app
```

시나리오 없이 **모든 간선이 가능하다고 가정**하고 전체를 분석한다. 완료 경로 3개, 순환 2개(`implement ⇄ review`, `spec → spec`),
막다른 stage 없음, 판정 "end 에 도달할 수 있고 막다른 stage 가 없다"(종료 코드 0)가 나온다.
순환은 `[end 로 나갈 수 있음]` 이므로 정상적인 개정 루프다.

이제 일부러 고장 낸다. 깨끗한 복사본을 만들고, `review` 에서 `handoff` 로 가는 간선을 지운다.

```powershell
Remove-Item $work -Recurse -Force
Copy-Item templates\memo-app $work -Recurse
$t = Get-Content "$work\factory.yaml" -Raw -Encoding UTF8
$old = "        - stage: handoff`n          when: 수정 없이 통과한 경우.`n"
$t.Contains($old)          # True 여야 한다
Set-Content "$work\factory.yaml" $t.Replace($old, "") -Encoding UTF8 -NoNewline
uv run sglab explore $work
uv run sglab validate $work
```

- `explore`: `막다른 stage: implement, review, spec`, 순환이 `[탈출 불가]`, 판정 "막다른 stage 가 있다", **종료 코드 1**.
- `validate`: 같은 문제를 `bp.stage-dead-end` **경고 3건**으로 알리지만 오류는 0건이라 **종료 코드 0**이다(스펙 밖 확장 검사라 경고).

둘은 같은 결함을 다른 방식으로 본다. `validate` 는 스펙이 허용하는지(형식과 규칙)를, `explore` 는 어느 경로로 가도 끝나는지(흐름)를 본다.
두 명령 모두 `--format json` 으로 기계가 읽는 출력을 낸다. 예: `(uv run sglab explore templates\memo-app --format json | ConvertFrom-Json).paths`
(키 목록은 [usage.md](usage.md)).

`explore` 는 중첩 scope 까지 따라가며, `when` 의 참거짓을 모르므로 "일어날 수 **있는** 일"의 상한이라는 점도 기억한다([decisions.md](decisions.md) D25).

## 13단계: 정리

```powershell
Remove-Item $work -Recurse -Force
Remove-Item "$env:TEMP\sglab-scn.yaml" -ErrorAction SilentlyContinue
```

## 다음 단계

- 내 팩토리를 만들려면 [authoring-guide.md](authoring-guide.md).
- `simulate` 와 `explore` 옵션·종료 코드는 [usage.md](usage.md), 실행 의미를 정한 해석은 [decisions.md](decisions.md) 의 D19~D25.
- 진단 코드를 찾아보려면 [diagnostics.md](diagnostics.md).
- 검증기 소스를 읽으려면 [architecture.md](architecture.md).
- 직접 검사 규칙을 추가해 보는 과제: [architecture.md](architecture.md) 의 "새 규칙 추가하기".
