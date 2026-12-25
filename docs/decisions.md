# 스펙 해석과 결정

OFS v0.2.0(커밋 `131a6e0`)이 답을 주지 않거나 표현이 모호한 곳에서 **우리가 내린 해석**을 모은다.
검증기를 고치거나 진단이 왜 그렇게 나오는지 궁금할 때 읽는다.

- 스키마 사본(`src/sglab/ofs_schemas/*.json`)은 원본이다. 스펙이 모호하면 코드로 덮어쓰지 말고 **여기에 결정을 기록**한다.
- 구현하지 않고 미룬 항목과 범위 밖 항목은 [scope.md](scope.md) 에 있다.
- 각 결정에는 ID(D1~)를 붙였다. 코드 주석과 다른 문서는 이 ID 로 가리킨다.
- 진단 코드의 뜻과 해결법은 [diagnostics.md](diagnostics.md).

## 한눈에 보기

| 분류 | 결정 |
|---|---|
| 읽기 | [D1](#d1-yaml-은-12-로-읽는다) YAML 1.2 · [D2](#d2-키와-날짜) 키와 날짜 · [D3](#d3-frontmatter-펜스) frontmatter 펜스 · [D4](#d4-줄바꿈과-bom) 줄바꿈과 BOM · [D5](#d5-심볼릭-링크) 심볼릭 링크 |
| 스키마 | [D6](#d6-스키마-id-주입) `$id` 주입 · [D7](#d7-cron-형식) cron · [D8](#d8-스키마와-본문-규칙의-분담) 스키마와 본문 규칙 분담 |
| 구조·참조 | [D9](#d9-routers-와-workerrole) `routers`, `workerRole` · [D10](#d10-agentdefaults) `agentDefaults` · [D11](#d11-로컬-이름-규칙) 이름 규칙 · [D12](#d12-공유-컴포넌트는-확인-불가로-다룬다) 공유 컴포넌트 · [D13](#d13-foreman-은-정적으로-확정할-수-없다) foreman |
| 규칙 | [D14](#d14-웹훅-자격-증명-헤더-목록) 자격 증명 헤더 · [D15](#d15-게이트-응답-참조) 게이트 참조 |
| blueprint | [D16](#d16-prompt-파일-경로) prompt 경로 · [D17](#d17-워커-포함-관계) 포함 관계 · [D18](#d18-막다른-stage) 막다른 stage |
| 미니 런타임 | [D19](#d19-전이-선택은-시나리오가-정한다) 전이 선택 · [D20](#d20-게이트-응답은-기록만-한다) 게이트 · [D21](#d21-단계-상한) 단계 상한 · [D22](#d22-지원-범위와-거부-조건) 지원 범위 · [D23](#d23-중첩-scope) 중첩 scope · [D24](#d24-시나리오-없는-정책-모드) 정책 모드 · [D25](#d25-탐색-모드) 탐색 모드 |
| 에이전트 실행 | [D26](#d26-실행-모델) 실행 모델 · [D27](#d27-전이-선택) 전이 선택 · [D28](#d28-게이트와-gate-pending) 게이트 · [D29](#d29-안전-장치와-그-한계) 안전 장치 · [D30](#d30-기록과-종료-상태) 기록 |

---

## 읽기

### D1. YAML 은 1.2 로 읽는다

- **스펙이 말하지 않는 것:** YAML 버전. 1.1 이면 `yes`, `no` 가 불리언이 된다.
- **결정:** YAML 1.2(ruamel.yaml 기본값)로 읽는다. `yes` 는 문자열이다.
- **구현:** `parse.py`. 테스트 `test_parse.py` 의 `test_yaml_1_2_booleans`.

### D2. 키와 날짜

- **스펙이 말하지 않는 것:** 매핑 키가 문자열이 아닐 때, 날짜 값의 처리.
- **결정:** 비문자열 키는 거부한다(`parse.non-string-key`). 날짜는 ISO 문자열로 바꿔 JSON 데이터 모델로 검증한다.
- **구현:** `parse._to_json_model`.

### D3. frontmatter 펜스

- **스펙이 말하지 않는 것:** 펜스의 정확한 문법(후행 공백, `...` 종결 등).
- **결정:** 줄 전체가 `---` 인 것만 펜스다(후행 공백 허용). 문서 첫 줄에서 시작해야 한다. 열기와 닫기가 없으면 각각 `parse.frontmatter-open`, `parse.frontmatter-close`.
- **구현:** `parse.parse_markdown`.

### D4. 줄바꿈과 BOM

- **스펙의 표현:** 줄바꿈 정규화는 SHOULD.
- **결정:** 항상 정규화한다(CRLF, CR → LF, BOM 제거). Windows 에서 저장한 파일이 그대로 통과해야 하기 때문이다.
- **구현:** `parse.normalize_newlines`.

### D5. 심볼릭 링크

- **스펙의 표현:** 심볼릭 링크를 따라가지 않는 것이 SHOULD NOT(따라가면 안 되는 쪽).
- **결정:** MUST 처럼 취급한다. 건너뛰고 `layout.symlink-skipped` 경고를 낸다.
- **구현:** `loader.py`. 이 테스트는 Windows 에서 skip 된다.

## 스키마

### D6. 스키마 `$id` 주입

- **문제:** 스키마 파일에 `$id` 가 없는데 서로 **상대 `$ref`** 로 참조한다.
- **결정:** 메모리에서만 가짜 `$id`(`https://sglab.invalid/ofs/0.2.0/<파일>`)를 붙여 `referencing` 레지스트리에 등록한다. 원본 JSON 은 수정하지 않는다.
- **구현:** `schema_validate._schemas`.

### D7. cron 형식

- **스펙이 말하지 않는 것:** cron 문법. 본문에는 "UTC" 만 있고, 형식은 스키마의 정규식에만 있다(5필드 또는 `@descriptor`).
- **결정:** 스키마의 정규식을 사실상의 정의로 삼는다. 의미(실제 실행 시각)는 해석하지 않는다.
- **구현:** 스키마 `inlineSchedule`. 코드 없음.

### D8. 스키마와 본문 규칙의 분담

- **문제:** 스키마가 강제하는 것과 SPEC 본문이 강제하는 것이 다르다.
  예: 스키마는 scorer label 이 2개 이상이기만 요구하지만, "합격·불합격 label 이 각 1개 이상", label 값 유일성, scorer 본문이 비어 있지 않을 것은 본문에만 있다.
- **결정:** 스키마로 못 잡는 규칙은 `invariants.py` 가 맡는다. 반대로 **스키마가 이미 잡는 규칙은 다시 검사하지 않는다**(같은 문제가 두 번 보고되는 것을 막는다).
- **구현:** `invariants._check_scorers` 외.

## 구조와 참조

### D9. `routers` 와 `workerRole`

- **`routers/`:** 스펙에 이름만 있고 스키마와 설명이 없다. 검증하지 않고 `layout.routers-unsupported`(info)로 알린다.
- **`workerRole`:** 값은 7개이지만 스펙이 의미를 주는 것은 `foreman` 과 `custom` 뿐이다. 검증기는 `foreman` 에만 의미를 주고 나머지는 레이블로 본다.

### D10. `agentDefaults`

- **스펙이 말하지 않는 것:** `agentDefaults` 를 제거하는 시점.
- **결정:** 스키마가 받아 주는 대로 둔다(`workerDefaults` 와 동시 사용만 금지).

### D11. 로컬 이름 규칙

- **스펙이 말하지 않는 것:** 로컬 worker 이름 규칙(공유 컴포넌트 이름 규칙만 있다).
- **결정:** 검증하지 않는다. 디렉터리 이름을 그대로 쓴다.

### D12. 공유 컴포넌트는 "확인 불가"로 다룬다

- **문제:** `warp/...` 같은 공유 참조는 스펙 §4.1 상 **런타임**에 해석하고 실패하면 오류다. 정적 검증기는 해석하지 않는다.
- **결정:** 해석하지 않고 `inv.shared-unresolved` **경고**로 드러낸다. 정의되지 않은 import alias 는 오류(`inv.import-alias-undefined`).
  공유 컴포넌트나 blueprint `extends` 때문에 확인할 수 없는 것은 오류가 아니라 `*-unverified` 경고로 낮춘다.
- **구현:** `context.Ctx.check_ref`.

### D13. foreman 은 정적으로 확정할 수 없다

- **문제:** 유효한 foreman 은 공유 컴포넌트가 공급할 수 있다.
- **결정:** 공유 컴포넌트가 가능한 상태에서 로컬 foreman 이 없으면 오류가 아니라 `inv.foreman-unverified` 경고. 가능성이 없으면 `inv.foreman-count` 오류.
- **구현:** `invariants._check_workers`.

## 규칙

### D14. 웹훅 자격 증명 헤더 목록

- **스펙이 말하지 않는 것:** `deliveryIdHeader` 에 쓰면 안 되는 "자격 증명 헤더"의 전체 목록. 예시(`Authorization`, `Cookie`)뿐이다.
- **결정:** 대소문자를 무시하고 `authorization`, `proxy-authorization`, `cookie`, `set-cookie`, `x-api-key`, `x-auth-token` 을 거부한다(`inv.webhook-header-credential`). **우리의 목록**이며 스펙이 정한 것이 아니다.
- **구현:** `invariants._CREDENTIAL_HEADERS`.

### D15. 게이트 응답 참조

- **문제:** 스펙은 `to` 간선이 게이트의 응답을 "게이트 이름으로 참조한다"고 하지만, 스키마의 간선에는 `stage` 와 `when` 뿐이다.
- **결정:** 참조 문법이 없으므로 검증하지 않는다. `when` 의 자연어에 맡긴다.

## blueprint

### D16. prompt 파일 경로

- **스펙이 말하지 않는 것:** `prompt.file` 의 경로 구분자(Windows `\`)와 대소문자 규칙.
- **결정:** `\` 는 `/` 로 정규화해 해석한다. 절대 경로, 드라이브 문자, `..`, 심볼릭 링크 탈출은 거부한다(`bp.prompt-file-outside-root`). 이름 비교는 대소문자를 구분한다.
- **구현:** `blueprint._check_prompt`.

### D17. 워커 포함 관계

- **문제:** 워커 포함 관계 규칙(§5.3)의 "scope 를 담당한다"가 leaf stage 를 포함하는가.
- **결정:** **scope 를 담당하는 워커**만 포함 관계의 노드로 본다(자기 자신을 포함하면 순환). leaf stage 는 foreman 배치 금지 검사(`bp.foreman-in-nested-scope`)에만 쓴다.
- **구현:** `blueprint._check_containment`.

### D18. 막다른 stage

- **문제:** 스펙은 `start` 에서 도달할 수 없는 stage 를 허용하지만, **도달 가능한데 `end` 로 갈 수 없는** stage 에 대해서는 말이 없다. 무한 루프를 막는 장치가 스펙에 없다는 점([scope.md](scope.md))과 이어진다.
- **결정:** 스펙 밖 확장 검사로 경고한다(`bp.stage-dead-end`, `[ext]`).
- **구현:** `blueprint._check_graph`.

## 미니 런타임

`sglab simulate` 가 따르는 실행 의미다. 스펙이 정하지 않은 부분이라 모두 **우리의 해석**이다.
에이전트는 실행하지 않는다(worker 는 이름만 기록).

### D19. 전이 선택은 시나리오가 정한다

- **스펙이 말하지 않는 것:** 자연어 `when` 을 누가 어떻게 평가하는가. 여러 개가 맞거나 하나도 안 맞을 때.
- **결정:** 시나리오 파일의 `transitions.<stage>` 목록을 그 stage 를 **떠날 때마다 앞에서부터 하나씩 소비**한다. 선택은 해당 간선의 후보에 있어야 한다.
  `to` 가 문자열(무조건 전이)이면 시나리오 항목이 필요 없다. `to` 가 목록이면 후보가 하나뿐이어도 시나리오가 고른다(조건이 거짓인 경우를 표현할 수 있게).
  `start.to` 가 목록이면 키 `start` 를 쓴다. 항목이 없으면 `stuck`, 후보 밖이면 `invalid-choice` 로 멈춘다.
- **구현:** `runtime._Cursor.choose`.

### D20. 게이트 응답은 기록만 한다

- **문제:** 게이트 응답이 어떤 간선을 고르게 하는지 스펙이 문법을 정하지 않았다([D15](#d15-게이트-응답-참조)).
- **결정:** `gates.<게이트 이름>` 목록을 그 게이트가 있는 stage 를 **방문할 때마다** 하나씩 소비해 방문 기록에 남긴다. 응답이 전이를 **결정하지는 않는다**(전이는 D19). 항목이 없으면 기록하지 않는다.
- **구현:** `runtime._Cursor.gate_response`.

### D21. 단계 상한

- **문제:** 스펙에는 순환을 끝내는 장치가 없다([D18](#d18-막다른-stage), [scope.md](scope.md)).
- **결정:** 방문 횟수가 상한(기본 50, 시나리오의 `maxSteps`)에 닿으면 `step-limit` 로 멈춘다. 상한은 stage 별이 아니라 **전체 방문 수**다.
- **구현:** `runtime._walk`.

### D22. 지원 범위와 거부 조건

- **결정:** 인라인 중첩 scope([D23](#d23-중첩-scope))는 따라간다. `extends`(공유 blueprint)는 내려받지 않으므로 `unsupported` 로 멈춘다(조용히 틀리게 돌지 않기 위해).
  검증 오류가 있는 팩토리는 실행을 거부한다(`ScenarioError`, CLI 종료 코드 2). 시나리오의 알 수 없는 키도 거부한다(오타 방지).
- **구현:** `runtime.simulate`, `Scenario.load`.

### D23. 중첩 scope

- **스펙이 말하지 않는 것:** 중첩 scope stage 에 들어가고 나올 때의 실행 순서, 안쪽 `end` 의 의미, 시나리오에서 안쪽 선택을 가리키는 방법.
- **결정:**
  - stage 에 `stages` 가 있으면 중첩 scope 다. 그 stage 를 **방문**(기록)한 뒤 안쪽 `start.to` 에서 출발해 안쪽 stage 를 따라간다.
  - 안쪽 `end` 는 **그 scope 만** 끝낸다. 그 뒤 중첩 scope stage 자신의 `to` 를 고른다(`to` 가 목록이면 시나리오가 고른다).
  - stage 이름이 blueprint 전체에서 유일하므로(스펙 §5.3) `transitions` 키는 그대로 stage 이름이다.
    안쪽 `start.to` 가 목록이면 키는 `<중첩 scope stage>/start` 다(stage 이름에는 `/` 가 못 들어가서 충돌하지 않는다).
  - 방문 기록에는 중첩 scope stage 와 안쪽 stage 가 모두 한 단계씩 남고(`Step.scope` 에 감싼 scope 경로), 단계 상한([D21](#d21-단계-상한))에도 모두 센다.
  - 중첩 scope stage 에 `gates` 가 있으면 들어가는 시점에 한 번 소비해 기록한다([D20](#d20-게이트-응답은-기록만-한다)).
- **구현:** `runtime._run_scope`.

### D24. 시나리오 없는 정책 모드

- **문제:** 시나리오는 사람이 고른 경로만 시험한다. 스펙에 순환 상한이 없으므로([D18](#d18-막다른-stage), [D21](#d21-단계-상한)) "고르다 보면 영원히 도는" 경우를 기계가 찾아볼 수단이 필요하다.
- **결정:** 시나리오에 고를 항목이 없을 때 **정책**이 대신 고른다. 시나리오의 명시적 선택이 항상 우선이고, 정책은 비어 있거나 소진된 부분만 채운다.
  - `first`: 항상 첫 후보. `last`: 항상 마지막 후보.
  - `loop`: 이미 고른 적 있는 stage 로 되돌아가는 간선을 우선하고, 없으면 아직 안 가 본 비-`end` 후보, 그것도 없으면 첫 후보. 순환이 끝나지 않는 최악의 경우를 시험한다.
  - 정책이 없으면(기본) 예전처럼 `stuck` 으로 멈춘다(엄격 모드).
  - 정책은 시나리오의 `policy` 키 또는 `--policy` 로 정하고, 명령줄이 시나리오 파일보다 우선한다. `--max-steps` 도 같다.
  - 상한에 닿으면 가장 많이 방문한 stage(2회 이상, 최대 3개)를 메시지에 알린다.
- **한계:** 정책은 **한 가지 경로**만 본다. 모든 경로를 열거하지 않으므로 "순환이 없다"를 증명하지는 못하고, "이 경로에서 순환한다"만 보여 준다.
- **구현:** `runtime._Cursor._pick`, `runtime._repeat_summary`.

### D25. 탐색 모드

- **문제:** 정책 모드([D24](#d24-시나리오-없는-정책-모드))는 한 경로만 본다. "순환이 있는가", "end 로 못 가는 stage 가 있는가"를 증명하려면 모든 경로를 봐야 한다.
- **결정:** `when` 은 자연어라서 참거짓을 알 수 없으므로 **모든 간선이 가능하다고 가정**한 상태 그래프로 분석한다(최악의 경우를 포함하는 상한). 게이트는 전이에 영향이 없으므로([D20](#d20-게이트-응답은-기록만-한다)) 무시한다.
  - **노드:** "stage 방문 중"과 "중첩 scope 를 막 빠져나옴"([D23](#d23-중첩-scope)). 안쪽 `end` 는 후자를 거쳐 바깥 stage 의 `to` 로 이어진다.
  - **완료 경로:** 같은 노드를 두 번 지나지 않는 start→end 경로를 열거한다. 개수 상한(`--limit`, 기본 50)과 확장 횟수 안전장치가 있고, 넘으면 "일부만 표시"로 알린다. 상한은 판정과 순환 분석에 영향이 없다.
  - **순환:** 강연결 요소(SCC)로 찾는다. 3개 이상이면 순서가 하나로 정해지지 않으므로 화살표 순서로 꾸미지 않고 묶음으로 표시한다. end 로 갈 수 있으면 탈출 가능, 없으면 탈출 불가.
  - **막다른 stage:** 도달할 수 있지만 end 로 갈 수 없는 stage. 정적 검증의 `bp.stage-dead-end`([D18](#d18-막다른-stage))와 같은 문제를 중첩 scope 까지 포함해 구체적인 경로와 함께 보여 준다. 정적 검증은 그대로 둔다.
  - **`extends`:** 내려받지 않으므로 더 가지 않는 불투명 노드로 두고 `unsupported` 로 알린다. 그 뒤가 막혔다고 오판하지 않도록 막다른 stage 로 세지 않는다. 그 때문에 end 까지 가는 경로가 없으면 판정은 "확인하지 못했다"다.
  - **판정(`ok`):** end 에 도달할 수 있고 막다른 stage 가 없다. 순환과 도달 불가 stage 는 실패로 보지 않는다(스펙이 허용하고 개정 루프는 정상 설계다).
- **구현:** `explore.explore`.

---

## 에이전트 실행

`sglab run` 이 따르는 실행 의미다. 미니 런타임([D19](#d19-전이-선택은-시나리오가-정한다)~[D25](#d25-탐색-모드))의 `simulate` 를 그대로 쓰되, 전이 선택·게이트 응답·stage 실행을 실행기(`executor.AgentExecutor`)가 맡는다. 스펙이 정하지 않은 부분이라 모두 **우리의 해석**이다.

### D26. 실행 모델

- **스펙이 말하지 않는 것:** worker 를 어떤 프로세스로, 어떤 문맥으로 실행하는가.
- **결정:** leaf stage 하나는 `claude -p` 한 번이다. 세션은 남기지 않고(`--no-session-persistence`), stage 사이의 전달은 에이전트가 쓴 `summary` 만으로 한다.
  - 시스템 프롬프트는 worker 본문 + 작업 규칙 + 해당 worker 의 스킬(공용 스킬 포함). 사용자 프롬프트는 요청 + 지금까지의 요약·게이트 응답 + stage 프롬프트(`prompt.file` 은 팩토리에서 읽는다) + 입력·산출 + 게이트·후보.
  - 응답은 `--json-schema` 로 강제한다(`summary`, 필요하면 `openGates`, `next`).
  - 중첩 scope stage([D23](#d23-중첩-scope))는 실행하지 않고 안쪽으로만 따라 들어간다.
  - 호출은 stdin 에 UTF-8 바이트로 프롬프트를 넘긴다(Windows 텍스트 모드가 줄바꿈을 바꾸지 않게 바이트 모드).
- **한계:** 이전 stage 의 대화·도구 결과는 전달되지 않는다. 필요한 것은 `summary` 에 적도록 시스템 프롬프트가 요구한다. `--max-turns` 는 `claude --help` 에 보이지 않아 쓰지 않았다(확인하지 못함).
- **구현:** `agent.call_agent`, `executor.AgentExecutor.run_stage`.

### D27. 전이 선택

- **스펙이 말하지 않는 것:** 자연어 `when` 은 누가 평가하는가([D19](#d19-전이-선택은-시나리오가-정한다)의 실행판).
- **결정:** 에이전트가 고른다.
  - `to` 가 문자열이거나 후보가 하나뿐이면 묻지 않는다.
  - 후보가 둘 이상이고 게이트가 없으면, 작업 호출의 구조화 응답에 `next`(후보 enum)를 함께 받는다.
  - 게이트가 있는 stage 는 사람의 응답이 분기를 좌우할 수 있으므로 응답을 받은 **뒤에** 별도의 읽기 전용 호출(`decide`, 권한 모드 `plan`, 도구 `Read/Grep/Glob`)로 고른다. 게이트가 열리지 않아도 같은 경로다.
  - 후보 밖의 선택은 `invalid-choice` 로 멈춘다.
- **구현:** `executor.AgentExecutor.decide`, `runtime._decide`.

### D28. 게이트와 `gate-pending`

- **결정:** `when` 이 없는 게이트는 항상 열리고, 있으면 에이전트가 `openGates` 로 판단해 연다. 열린 게이트는 터미널에서 사람이 응답한다([D20](#d20-게이트-응답은-기록만-한다)과 달리 응답이 분기 판단의 근거가 된다).
  - 빈 응답은 3번까지 다시 묻는다. 입력이 끝났거나(EOF) 계속 비어 있으면 `gate-pending` 으로 멈춘다. 비대화형 실행에서 게이트를 만나면 이렇게 끝난다.
- **한계:** 중단한 실행을 이어서 하는 기능은 없다. 다시 실행하면 처음부터다.
- **구현:** `executor.AgentExecutor.gate`.

### D29. 안전 장치와 그 한계

- **전제:** 격리가 없으므로 에이전트는 사용자 계정 권한으로 돈다(샌드박스가 아니다). 사용자가 정한 범위: 전체 blueprint 자동 실행, 권한 모드 `acceptEdits`, 시간 제한만(비용 상한 없음), 작업 폴더 `workspace/`.
- **결정:** 실제 CLI 로 확인한 동작에 기대어 다음을 항상 건다.
  - `--restricted`: 사용자 설정·훅·플러그인을 무시한다(자식 프로세스에서 사용자 훅이 무인 실행을 막지 않게). `--permission-prompts none`: 물어보지 않고 거부한다. `--bare` 는 API 키가 필요해 쓸 수 없다.
  - 작업 폴더 안에서만 읽기·쓰기가 되고 밖은 거부된다. 작업 폴더가 팩토리 정의와 겹치거나(같음·상위·하위) 파일 시스템 루트면 실행 전에 거부한다.
  - worker 역할별 `--tools`: implement 는 읽기 + Edit/Write/Bash, spec 은 읽기 + Edit/Write, 나머지는 읽기 전용. Bash 는 `uv run pytest*`, `uv sync*` 만 허용 목록에 둔다. `bypassPermissions` 는 쓰지 않는다(권한 모드는 `acceptEdits`/`plan` 만 선택 가능).
  - stage 당 타임아웃(기본 900초). 넘으면 프로세스 트리를 종료하고 `agent-timeout`. 전체 방문 상한(기본 50, [D21](#d21-단계-상한)).
  - 실행 전에 설정(작업 폴더, 모드, 한도)을 보여 주고 확인을 받는다(`--yes` 로 생략, 비대화형은 `--yes` 가 필요).
- **알려진 한계:** 비용 상한이 없다. `acceptEdits` 는 작업 폴더 안의 파일 시스템 명령(`mkdir`, `rm -rf` 등)을 자동 승인한다. 읽기 전용 명령 일부는 허용 목록과 무관하게 실행된다. `spec → spec` 개정 루프는 방문 상한으로만 끊긴다.
- **구현:** `agent.build_command`, `executor.check_workdir`, `cli._confirm_run`.

### D30. 기록과 종료 상태

- **결정:** 실행마다 `--log-dir`(기본 `.sglab-run/`) 아래 `YYYYMMDD-HHMMSS/` 를 만들고, 호출마다 `NN-<stage>-<work|decide>.json`(프롬프트, 시스템 프롬프트, 도구, 응답, 비용, 소요, 턴, 거부된 도구 호출 또는 오류)을 남긴다. 전체 결과는 `run.json`(= `--format json` 출력)이다.
  - 새 종료 상태: `agent-error`, `agent-timeout`, `agent-not-found`, `gate-pending`(기존: `completed`, `stuck`, `invalid-choice`, `max-steps` 등). 종료 코드는 `completed` 만 0, 입력 오류는 2.
  - `Trace.meta`(`totalCostUsd`, `agentCalls`)와 `Step.run` 은 에이전트 실행에서만 JSON 에 나타난다. 기존 simulate 출력은 바뀌지 않는다.
- **구현:** `executor.AgentExecutor._call/_log`, `cli._cmd_run`.

---

## 새 결정을 추가하는 방법

1. 가장 가까운 분류 아래에 다음 ID 로 항목을 추가한다.
2. **스펙이 말하지 않는 것(또는 모호한 표현) → 결정 → 구현 위치** 순서로 쓴다.
3. 스펙에 없는 검사라면 진단의 `spec` 을 `ext` 로 하고 보통 warning 으로 둔다([architecture.md](architecture.md)).
4. 위 "한눈에 보기" 표와 [diagnostics.md](diagnostics.md) 를 갱신한다.
