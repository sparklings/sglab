# Changelog

형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)를 따른다.

## [Unreleased]

### Changed
- 블로그 CRUD 실측(docs/blog-measurements.md): 웹 UI 경로(요청 > 게이트 > 미리보기 > 릴리즈)로 $0.98 에 v0.1 릴리즈, 브라우저에서 CRUD 동작 확인.
- 실행이 실제로 쓴 모델 표시(D67): `runs` 텍스트·`/api/runs`·대시보드 실행 표·상세에 모델별 비용을 보인다(모델 미지정이면 CLI 기본 모델 표시).
- 모델 미지정 경고(D66): `run` 시작 요약, `serve --control` 시작·새 요청 폼에서 모델이 정해지지 않았음을 경고한다(비메모 실측에서 기본 모델이 3~4배 비쌌던 일). `workspace/` 의 이전 결과물은 `.sglab/archive/workspace-memo-20261226/` 로 옮기고 README 를 결과물 중립으로 고쳤다.
- 비메모 웹 앱 실측(docs/nonmemo-measurements.md): 회의실 예약·재고 JSON API 가 각각 $0.90·$0.84 로 첫 시도에 릴리즈까지 완료. 결과물 중립(D65)이 실제 에이전트 실행에서 확인됐다.
- 결과물 중립(D65, 전체 점검): 팩토리 이름·스킬(`memo-app-layout`→`web-app-layout`)·stage/워커 문구·요청 예시에서 메모 앱 전용 표현을 뺐고, 점검 도구(`probe_deliverable.py`)가 앱의 `url_map`·폼에서 시험 대상을 찾도록 바꿨다(인자 없는 GET 의 5xx 도 실패). 패키지 설명·문서의 "학습용" 표현을 정리하고 README·usage 를 D59~D64 에 맞게 고쳤다.
- 지원 백엔드 고정(D54): 코딩 에이전트는 Claude Code 와 opencode 두 가지(하나를 골라 사용)이고, gemini·codex·aider 는 감지하지 않는다. 설정 화면에는 확장 방법만 안내한다.

### Fixed
- 웹 폼 본문이 UTF-8 이 아닐 때(퍼센트 인코딩된 cp949 등) 글자가 U+FFFD 로 바뀌어 에이전트 요청이 깨지던 것을 400 으로 거절한다(D68).
- verify: 작업 폴더가 상대 경로일 때 점검 도구가 경로를 이중으로 풀어 실패하던 것을 절대 경로로 고쳤다(서버 점검 실측에서 발견).
- 리뷰 수정 요청 계산(D58·D61): 리뷰가 verify 실패 뒤 verify 로 앞으로 가는 것도 수정 요청으로 세어 `--max-review-rounds` 가 정상 실행을 멈출 수 있던 것을, 처음 리뷰 전에 지난 stage 로 되돌아갈 때만 세도록 고쳤다.
- release 원자성(N4): 아카이브 등 중간 단계가 실패하면 태그·릴리즈 커밋·CHANGELOG 변경을 되돌린다. 릴리즈 커밋 본문에 `Run-Id:` 를 남겨, 같은 실행을 이어하면 버전을 늘리지 않고 기존 릴리즈의 아카이브만 다시 만든다.
- release: `--log-dir` 가 상대 경로일 때 `git archive` 가 작업 폴더 기준으로 해석되어 아카이브 생성이 실패하던 것을 절대 경로로 고쳤다(E6 에서 발견, 회귀 테스트 추가). 실패한 시도가 태그를 남기는 비원자성은 todo N4 에 기록.

### Added
- 확인 시나리오(P8, D71): spec 이 `SPEC.md` 의 `sglab-checks` 블록에 요구를 시험하는 시나리오(웹은 단계·저장·치환·기대, CLI 는 인자·표준입력)를 쓰고, verify 가 서버 점검의 임시 서버에서 돌려 "확인 시나리오" 로 보고한다(실패는 verify 실패). 오래된·없는 블록은 막지 않고 알린다. 실측: 블로그 조회수 요청 $1.11 에 v0.4, 조회수 증가를 뺀 구현은 GET 점검을 통과하지만 시나리오는 2/5 통과(`docs/p7-p8-measurements.md`).
- 변경 보기(P7, D70): 실행 상세·릴리즈 게이트에 변경 파일 수와 diff(`/runs/<id>/changes`, `GET /api/runs/<id>/changes`). 게이트 대기 중에는 기준 커밋과 작업 폴더, 끝난 뒤에는 기준·결과 커밋. 크기 상한과 잘림 표시, 에이전트 호출 없음.
- 결과물(프로젝트, D69): `workspace/<이름>/` 여러 결과물 중 대시보드에서 고르고 만든다. `GET /api/projects`, `POST /api|ui/projects/select·create`, 요청의 `project`. 실행·릴리즈 표에 결과물 이름, 이전 실행이 남긴 커밋되지 않은 변경 경고. 실측: `docs/p6-measurements.md`(블로그와 재고 API 나란히, 섞이지 않음).
- 릴리즈 취소 웹 버튼(D64): 대시보드 릴리즈 표에 상태(최신·이전·취소됨)를 보이고 최신 릴리즈에만 확인 체크가 있는 취소 폼을 둔다(`POST /api/release/cancel`, `/ui/release/cancel`). 토큰·확인 필요, 실행 중이면 거절(409), 같은 번호로 다시 낸 릴리즈와 섞이지 않게 커밋으로 대조한다.
- CLI 결과물 미리보기(D63): 진입 스크립트가 하나뿐인 명령줄 도구는 대시보드에서 인자·표준입력을 넣어 한 번 실행해 보고 종료 코드·출력을 본다(`POST /api/preview/run`, `/ui/preview/run`). 토큰 필요, 셸을 거치지 않음, 15초 제한·출력 20KB 제한, 한 번에 하나. API 전용 Flask 결과물은 기존 서버 미리보기로 이미 열린다. `GET /api/preview` 에 `kind` 추가.
- 서버를 띄운 점검(D62): verify 가 Flask 결과물을 임시 DB 로 빈 포트(127.0.0.1)에 잠깐 띄워 GET 경로에 5xx·연결 실패가 없는지 보고 프로세스 트리째 끝낸다(`서버 점검`, 막는 점검). 리다이렉트는 따라가지 않고 에이전트는 호출하지 못한다. 실제 Flask 결과물에서 통과, 500 경로를 넣은 복사본에서 실패를 확인.
- 운영·관측(P5, D61): 대시보드 맨 위에 실패한 최근 실행의 알림 배너(사유·다음에 할 일·상한 초과폭), 운영 지표(완료율·리뷰 수정 요청·verify 실패·회귀 경고 비율, 비용 추이)와 `GET /api/metrics`, 기록 파일의 `schemaVersion`(옛 기록은 0으로 읽고 문장 해석 폴백은 옛 기록에만), 릴리즈 게이트의 patch/minor 승인 버튼.
- 릴리즈 노트 길이 정리(D60 보강): 변경 이력 머리말은 600자, 스펙·구현·검토 섹션은 240자로 줄이고 `…` 로 표시한다. release_approval 프롬프트에도 600자 이내를 명시. P4 실측에서 항목이 천 자를 넘던 문제를 고쳤다.
- 일반화 실측(P4): 서로 의존하는 연속 변경 3건(`--format` → `--output` → `--stats`, 출력 계약 변경 포함)과 큰 코드베이스(합성 5,699줄) 버그 수정이 모두 첫 시도에 완료·verify 통과, 합계 $3.56. bump 제안 4건 타당. 약점: 릴리즈 노트가 김([docs/p4-measurements.md](docs/p4-measurements.md)). 합성 코드베이스 생성기 `tools/make_big_fixture.py` 추가.
- 릴리즈 완성도(P3, D60): 버전 올림 규칙(`v0.N` minor / `v0.N.P` patch, release_approval 의 제안을 사람이 `approved patch|minor` 로 바꿀 수 있음), 릴리즈 노트를 스펙·구현·검토·점검·회귀 경고 기록에서 모아 변경 이력에 기록, 최신 릴리즈를 되돌리는 `sglab release-cancel`(되돌림 커밋, 태그는 `canceled/` 로). 배포는 범위 밖으로 확정.
- 비용 집계 정확도(P2, D59): 실패·타임아웃 호출의 비용을 아는 만큼 총 비용에 넣고(모르면 `알 수 없음`으로 두고 평균으로 추정해 한도 판단·화면에만 쓴다), 오류 기록에 `costUsd`·`partialUsage` 를 남기며 이어하기가 이를 이어받는다. 비용 상한을 넘겼으면 메시지·요약(`overshootUsd`)에 초과폭을 밝힌다. 재실측: `--max-cost 0.3` → $0.3987·초과 $0.0987 표시, 타임아웃 호출은 $0.00 대신 실패 1건·부분 토큰·추정 $0.1286([docs/p2-measurements.md](docs/p2-measurements.md)).
- 막힘 처리(P1, D58): 리뷰 수정 요청이 `--max-review-rounds`(기본 4)번 반복되면 `review-limit` 로 멈추고, 에이전트가 `blocked` 를 보고하면 순환 대신 `blocked` 게이트로 사람에게 사유를 보여 지시·재시도·중단을 받는다. 풀 수 없는 요청이 $2.12 에서 $0.46 에 사람에게 올라오고, 지시로 이어해 완료됨을 실측했다([docs/p1-measurements.md](docs/p1-measurements.md)).
- todo.md 를 목표 중심으로 개편(2026-12-26 저녁): 팩토리 5조건(A~E), 오늘 한 일의 가치, 층별 성숙도 재평가, 우선순위 P1~P5(완료 기준 포함), 작업 방식, 다음 세션 시작 가이드. 다음 작업은 P1(막힘 처리).
- 실패하는 요청 실측: 비용 상한·타임아웃·방문 상한·작업 폴더 밖 쓰기·설치 불가 패키지·상한 후 이어하기 6건([docs/f1-measurements.md](docs/f1-measurements.md)). 안전 장치는 모두 멈췄고 폴더 밖 쓰기는 막혔다. 비용 상한 초과(호출 전 검사)·실패 호출 비용 누락·막힘을 올리는 길 없음(review↔implement 5바퀴, $2.12)을 확인했다.
- 이전 릴리즈 회귀 검사(N7, D57): verify 가 직전 릴리즈 태그의 `tests/` 를 새 코드에 돌려 실패·삭제된 테스트를 `회귀 검사` 경고로 알린다(막지는 않는다). 릴리즈 노트에 "기존 동작 변경" 으로 적도록 release_approval 프롬프트에 넣었다.
- 모순·모호한 요청 확인 게이트(N7, D56): 에이전트가 요청의 충돌·모호함을 해석했다고 `decisions` 로 보고하면 조건 게이트가 열리고, CLI·웹 게이트 화면·`/api/gates` 에 해석이 강조되어 보인다. 미리 승인하면 "검토 없이 승인" 경고를 남긴다. 같은 모순 요청을 실제 에이전트로 다시 돌려 게이트에서 멈추고 해석이 표시됨을 확인했다.
- 복잡한 요청 실측: 모순 요청·다기능 변경·구조 리팩터링 3건이 모두 `v0.3` 으로 완료·verify 통과([docs/m2-measurements.md](docs/m2-measurements.md)). 모순은 SPEC 에 가정을 적고 풀었으나 사람에게 묻지 않았다(todo N7).
- 기존 코드 수정 요청 실측: N3 결과물 3개에 기능 추가를 요청해 모두 `v0.2` 로 완료·verify 통과([docs/m1-measurements.md](docs/m1-measurements.md)).
- 일반화 검증(N3): CLI·API 전용·데이터 처리 요청을 claude sonnet-5-5 로 1건씩 실행해 모두 완료·verify 통과([docs/n3-measurements.md](docs/n3-measurements.md)). verify 는 진입 스크립트가 하나인 CLI·스크립트 결과물에 `--help` 실행 점검을 더한다. 팩토리 triage 문구에서 메모 앱 전제를 걷어냈다.
- 키보드 단축키(E5, D55): 작은 JS 파일 하나로 승인·수정 요청·다음 게이트·단계 이동·도움말(`?`), 입력칸 `Ctrl+Enter` 제출, `:focus-visible` 표시. 인라인 스크립트 없음, CSP 에 `script-src 'self'` 만 추가.
- E6 실측 비교: 같은 요청을 claude·claude+프록시·opencode 로 돌려 모두 완료·verify 통과를 확인하고 [docs/e6-measurements.md](docs/e6-measurements.md) 에 기록.
- opencode 백엔드(E4): 프로필의 `--backend opencode` 로 stage 를 opencode 에 맡긴다. 권한은 opencode 권한 규칙(전체 거부 후 역할별 허용)으로 걸어 작업 폴더 밖 접근과 허용 목록 밖 셸 명령을 막고(실측 확인), 설정은 호출마다 환경 변수로 격리한다. 호환 서버(FreeLLMAPI 등)를 직접 제공자로 정의하거나(키는 환경 변수 이름으로만) 사용자의 opencode 설정·모델을 쓴다. 구조화 응답은 JSON 블록 파싱 + 한 번 보정 요청. 모델 이름에서 셸 메타문자를 거절한다. 원격 `--server` 는 지원하지 않는다. 결정 D53.
- 환경설정(E3): 에이전트 프로필(백엔드·모델·호환 서버 주소·키 환경 변수 **이름**·비용 처리)을 `.sglab/settings.json` 에 두고, `sglab settings list|detect|test|use|set|remove` 와 `run --profile`, 웹 `/settings`(프로필 표·추가/수정·사용·삭제·연결 시험·이 PC 의 코딩 에이전트)로 다룬다. Claude Code 를 FreeLLMAPI 같은 호환 서버에 붙이는 것은 프로필만으로 된다. 키 값은 어디에도 저장·표시하지 않고, 이어하기는 처음 프로필을 쓴다. 연결 시험은 모델 수와 월 사용량을 보이며 서버가 상한을 주지 않으면 잔여량은 "알 수 없음"이다. 결정 D52.
- 백엔드 분기(E2): `AgentConfig` 에 `backend`·`env`·`cost_mode`·`profile`. `backends.call_backend` 가 이름으로 호출 함수를 고르고(지금은 `claude`), 설정의 환경 변수 값은 자식 프로세스에만 넘긴다. 무료 모델(`cost_mode=free`)은 금액 0·`costBasis: free` 로 기록하고 정가 환산 추정은 `listCostUsd` 로만 남긴다(비용 상한에 가상 금액을 세지 않는다). 호출 기록에 `backend`·`profile`. 결정 D51.
- 사용량·활동 기록(U4+E1): 호출 기록에 토큰 종류별(입력·출력·캐시 읽기/쓰기·사고)·모델별 사용량과 금액의 성격(`costBasis`: 정가 환산 추정/실비 등)을 남기고, `stream-json` 으로 사고·도구 호출·도구 결과 활동을 `trace` 로 남긴다. 실행 화면에 "토큰 사용량"·"호출 기록" 표, 호출 상세 화면 `/runs/<id>/calls/<파일>`. 호환 프록시·무료 모델에서 claude 가 보고하는 금액은 정가 환산 추정이라 화면에 그렇게 표시한다. 결정 D49, D50.
- 계획 수정(U3): 게이트 폼을 승인 버튼·수정 요청(피드백)·`SPEC.md` 직접 고치기로 나눴다. 직접 수정은 sglab 이 파일을 쓰고 차이를 `plan-edits.json` 에 남기며, 승인 응답에 "직접 수정했다"를 적어 이후 단계가 수정본을 따르게 한다. `GET/POST /api/runs/<id>/plan`, 상단 "응답하러 가기" 링크. 결정 D48.
- 가독성(U2): 요약·게이트 설명을 마크다운으로 안전하게 렌더링한다(`md.py`, 이스케이프 우선, http(s) 링크만, 이미지·원문 HTML 없음). 단계 표를 단계 카드로 바꾸고(마지막 단계는 펼침), 게이트 대기 화면에 "검토할 내용"(해당 stage 의 요약)을 폼 위에 보인다. 결정 D47.
- 진행 상태 한눈에(U1): 실행 화면 맨 위에 "지금 필요한 조치"(게이트 대기·실패·중단·진행 중)와 전체 stage 흐름(끝남·지금·대기·건너뜀, 방문 횟수·시간·비용)을 보이고, 중단·게이트 응답·이어하기를 그 아래로 올렸다. 대시보드 표에 "지금: stage". `flow.py`, API 의 `flow`·`current`. 결정 D46.
- 끊긴 실행 정리(N2): 서버가 하위 프로세스를 띄울 때 `job.json`(pid 등)을 남기고, 서버를 다시 켤 때 죽어서 끊긴 실행은 `interrupted` 로 표시한다(이어하기 가능). 서버가 꺼진 동안 살아 있던 프로세스(고아)는 실행 중으로 보이며 "실행 중단"으로 pid 기준으로 끝낼 수 있다. 결정 D45.
- 실행 중단(N2): 웹에서 실행 중인 작업을 중단할 수 있다(`POST /ui/runs/<id>/cancel`, `/api/runs/<id>/cancel`). 하위 프로세스를 트리째 끝내고 `job-end.json` 에 `cancelled` 를 남기며, 이어하기로 되살린다. 실행 화면에 "실행 중단" 버튼, 상태 `cancelled`·`interrupted`, `runs --prune` 은 이 기록을 기본으로 남긴다. 결정 D45.
- 운영 안전(S7): `run --max-cost`(옵트인 비용 상한, 종료 상태 `cost-limit`), `--retries`(일시적 실패 재시도), `--max-verify-failures`(기본 3, `verify-failed`), `--gate-timeout`(터미널 게이트 응답 시간). 이어하기에서 한도를 올릴 수 있고 `meta.json` 에 저장한다. 결정 D41.
- 결과물 미리보기: 대시보드에서 작업 폴더의 결과물(Flask)을 포트 4000 에 띄우고 끝내며, 새 창으로 여는 바로가기를 둔다(`preview.py`, `GET /api/preview`, `--preview-port`). 대시보드 기본 포트를 3944 로 바꿨다. 결정 D43(격리하지 않음), D44.
- 웹 요청 대기열: 실행 중이면 새 요청·게이트 응답·이어하기를 FIFO 대기열(최대 20, 파일에 저장, 취소 가능)에 넣는다. `GET /api/queue`, 대시보드 "대기열". 게이트 대기 시작 시각(`waitingSince`). `serve --control` 에 `--max-cost`, `--retries`, `--max-verify-failures`. 결정 D42.
- 대시보드(S4): `serve` 의 `GET /`(통계·실행 표·게이트·릴리즈)와 `GET /runs/<id>`(단계·요약·산출물·진행 출력). JS 없음, 모든 값 이스케이프, CSP. `/api/runs` 에 `running`, `/api/runs/<id>` 에 `pendingGate`·`progress`, `/api/runs/<id>/progress`. 결정 D39.
- 웹 UI(S5): `serve --control` 로 웹에서 실행 시작·게이트 응답·이어하기(한 번에 하나, 설정 고정, 권한 모드 `acceptEdits` 고정). POST 는 Host·Origin·토큰·본문 크기·UTF-8 검사. `run --run-id`, `run.json` 의 `pendingGate`. 결정 D40.
- 산출물 저장소화(S1): 작업 폴더를 git 저장소로 다루고 완료한 실행을 커밋·`run/<id>` 태그로 남긴다(`deliverable`, `baseCommit`). `runs` 에 `commit`·`tag`·`release`. 결정 D36.
- verify·release stage(S2): 운영 팩토리 blueprint 를 `review → verify → release_approval → release → handoff` 로 확장했다. verify(pytest + 점검 도구)·release(CHANGELOG, `v0.N` 태그, zip)는 에이전트 없이 sglab 이 실행하고 이어하기는 재생한다. 릴리즈는 사람이 `release_signoff` 게이트에서 승인한다. 점검 도구는 `src/sglab/probe_deliverable.py` 로 옮겼다. 결정 D37.
- `sglab serve`(S3): 실행 기록을 읽는 로컬 전용 읽기 API(`/api/runs`, `/api/runs/<id>`, `/api/gates`, `/api/releases`). GET 만, 루프백 전용. 결정 D38.
- `todo.md`: 프로젝트 목표, 층별 성숙도, 단계별 task.
- `sglab runs --prune --keep N [--include-incomplete] [--yes]`: 오래된 실행 기록 정리(기본은 목록만, 이어할 수 있는 기록은 남김). `src/sglab/probe_deliverable.py`: 결과물을 서버 없이 시험하는 점검 도구(큰 id, 긴 입력, 동시 생성, 검색 질의 등). 결정 D35.
- `sglab runs`: 실행 기록 폴더를 읽어 실행마다 상태·비용·호출 수·경로·루프 수·검토 결과를 요약한다(`--limit`, `--format json`). 끝까지 가지 못한 실행은 `incomplete` 로 로그에서 짐작한다. 결정 D33.
- `run --resume <기록폴더|latest>`: 멈춘 실행(`gate-pending`, 타임아웃, 오류, `step-limit`, Ctrl+C)을 같은 기록 폴더에서 이어한다. 처음부터 다시 걸으면서 기록된 호출·게이트 응답을 재생하고 기록이 끝나는 곳부터 실행한다. 게이트 응답도 기록하고 `meta.json`(요청, 작업 폴더 등, 팩토리 지문)을 남긴다. 종료 상태 `resume-mismatch`, Ctrl+C 는 종료 코드 130. 결정 D31.
- `run --gate-answer 게이트=응답`: 게이트 응답을 미리 지정한다(반복 가능, 방문 순서대로 소비, 소진되면 사람에게 묻는다, 쓰이지 않으면 경고, 결과 JSON 에 `gateAnswers`). 비대화형 실행에서 stdin 파이프 대신 쓴다. 결정 D28.
- 에이전트 실행: `sglab run <팩토리> --request "..."`. stage 마다 `claude -p` 를 실행해 blueprint 를 끝까지 진행한다. 분기는 에이전트가 고르고 게이트는 사람이 응답하며(`gate-pending`), 호출별 기록을 `.sglab-run/` 에 남긴다. 안전 장치는 `--restricted`, 역할별 도구, Bash 허용 목록, 작업 폴더 겹침 검사, stage 타임아웃이다. 결정 D26~D30.
- `runtime.simulate` 가 선택적 `Executor` 를 받는다. 종료 상태 `agent-error`, `agent-timeout`, `agent-not-found`, `gate-pending` 추가. 에이전트 실행에서만 JSON 에 `run` 이 나타난다(기존 출력은 그대로).
- 테스트: 가짜 claude(`tests/fixtures/fake_claude.py`)로 `agent.py`·`executor.py`·`run` CLI 를 시험한다(실제 호출 없음).

### Notes — 현황 (2026-12-25)
- **저장소:** 원격 `origin` = https://github.com/sparklings/sglab. 모든 commit·push 는 `develop` 에서 하고, 릴리즈 브랜치(main/master)에는 릴리즈된 버전만 담는다(AGENTS.md). 릴리즈 브랜치는 아직 원격에 없다.
- **완료:** S1~S5, S7, N1(격리하지 않음 D43, 결과물 미리보기 D44). 결정은 D1~D44, 테스트 454 통과·1 skip, `validate factory`·`templates/memo-app` 진단 0건.
- **실측:** 실제 에이전트 전체 경로를 CLI($0.089, 10호출)와 웹 UI($0.059, 8호출)로 확인했다. 모두 haiku 모델, 메모 앱 계열 결과물이다.
- **층별 성숙도(요약, 자세한 표는 `todo.md`):** 팩토리 정의 높음 · 관측·기록 중간~높음 · 오케스트레이션 중간~높음 · 산출물 테스트·대시보드 중간 · 릴리즈·웹 UI·다중 요청·운영·산출물 실행 낮음~중간 · 실행 환경은 의도적으로 낮음 · **일반화(다른 앱 종류·모델)가 가장 낮다.**
- **검토하고 보류한 것:** 코딩 에이전트 병렬화(브랜치·worktree 분리, PR, foreman merge). git 분리는 파일 충돌만 격리하고 권한·자원·의미 충돌은 해결하지 못하며, 요청 1건이 약 $0.06 에 몇 분이라 지금은 이득이 작다고 판단해 보류했다. 직렬 PR 흐름(브랜치 → PR → 도구 merge)은 별도 후보로 남겼다.
- **다음 작업:** 사용자가 개인 학습을 더 한 뒤 다시 시작한다. 후보는 `todo.md` N2(중단과 복구)·N3(일반화 검증)이며, 실제로 원하는 결과물을 팩토리에 넣어 본 뒤 막힌 것부터 고른다.

### Changed
- 운영 팩토리: `implement.md` 에 경계 입력 규칙(정수 id 범위 제한→404, 입력 검증→400, 경계 테스트)을 추가했다. 큰 id 로 500 이 나는 결과물이 5/6 → 0/4. `handoff` 는 서버 실행 확인을 "사람이 확인할 것" 으로 넘기고 리뷰어는 이를 필수·권장으로 삼지 않는다. 결정 D34.
- 운영 팩토리 `factory/factory.yaml` 의 review 전이 조건 문구를 `stages/review.md` 의 필수/권장 기준에 맞췄다(필수 수정 항목이 있으면 implement, 없으면 handoff). A/B 반복 실행에서 왕복 2/3 → 0/3, 평균 비용 $0.067 → $0.047(표본 3, 유의하지 않음). 결정 D32.
- 리뷰어(`review` 역할)가 `uv run pytest*` 만 직접 실행할 수 있다. 편집 도구는 없고, 편집 도구 없이 Bash 만 쓰는 역할은 권한 모드 `dontAsk` 로 실행한다(허용 목록 밖 명령 전부 거부). 운영 팩토리의 `stages/review.md` 에 pytest 직접 실행 절차와 수정 요청의 필수/권장 기준을 추가했다. 결정 D32.
- `run`: Bash 가 가능한 역할(implement)의 시스템 프롬프트에 허용 명령(`uv run pytest`, `uv sync`, 한 줄 단일 명령)을 알린다. 첫 전체 실행에서 implement 가 허용 목록을 몰라 복합 명령만 시도하다 거부당하고 pytest 를 실행하지 못했다.
- 프로젝트 폴더를 `C:\Cloud Files\OneDrive\sglab` 에서 `C:\Cloud Files\sglab` 로 옮겼다(OneDrive 밖). `.venv` 는 새 위치에서 다시 만들었고 `uv` 는 `link-mode = "copy"` 로 설정했다.
- 운영 팩토리 `factory/` 를 `templates/memo-app` 복사본으로 만든 뒤 메모 앱(Flask + SQLite, CRUD, 코드 저장소 없음)용으로 고쳤다.
  GitHub·CI 전제의 automations, webhooks, benchmarks 를 제거하고 `repositories: []` 로 두었으며, 폴더 구조 스킬 `memo-app-layout` 을 추가했다.
- 폴더 정리: `examples/memo-app` 은 `templates/memo-app`(복사해서 쓰는 기준 팩토리)으로, `examples/broken` 은 `tests/fixtures/broken`(시험용 입력)으로 옮겼다. `workspace/`(sglab 으로 개발하는 코드, git 제외)를 만들었다.
- 결과물 확인 포트를 TCP 4000 으로 정했다(80 은 쓰지 않는다).
- 운영 방향을 문서에 반영: 프로젝트는 하나만 운영하고 운영 팩토리 폴더는 `factory/` 로 한다. 웹서비스는 3944, 결과물은 80 포트(`docs/README.md`, `docs/scope.md`, `docs/authoring-guide.md`).
- `docs/spec-gaps.md` 를 `docs/decisions.md`(구현한 해석, ID D1~D18)와 `docs/scope.md`(보류·범위 밖)로 나누어 다시 썼다.
  `docs/overview.md` 는 `docs/README.md` 에 통합했다.

### Added
- `simulate` 와 `explore` 에 `--format json`. 키 이름은 공개 계약이며 `docs/usage.md` 에 기록했다. 입력 오류(종료 코드 2)는 JSON 이 아니라 stderr 로 알린다.
- 튜토리얼에 simulate·explore 실습(10~12단계)을 추가했다(시나리오 따라가기, 멈추는 경우, 정책으로 순환 시험, `validate` 와 `explore` 의 차이). README, `docs/` 의 범위·폴더·현황 서술과 AGENTS.md 를 현재 구현에 맞게 갱신했다.
- 탐색 모드: `sglab explore <팩토리>`. 시나리오 없이 모든 완료 경로, 순환(SCC), 막다른 stage, 도달 불가 stage 를 분석한다(중첩 scope 포함). 결정 D25.
- 시나리오 없이 순환을 시험하는 정책 모드: `sglab simulate --policy first|last|loop`, `--max-steps`, 시나리오의 `policy`. 상한에 닿으면 반복된 stage 를 알린다. 결정 D24.
- 미니 런타임이 인라인 중첩 scope 를 따라간다(안쪽 `end` 는 그 scope 만 끝냄, 시나리오 키 `<scope stage>/start`). 결정 D23.
- 줄바꿈 정책: `.gitattributes`(LF 통일, `.ps1`/`.bat`/`.cmd` 만 CRLF), `.editorconfig`, `.vscode/settings.json`. Windows 의 `core.autocrlf` 경고가 사라진다.
- 미니 런타임: `sglab simulate <팩토리> --scenario <파일>`. 시나리오가 정한 분기와 게이트 응답으로 blueprint 를 따라가 방문 경로를 출력한다(에이전트는 실행하지 않음). 결정 D19~D22.
- 문서 보강: `docs/` 에 README(개요 겸 색인), tutorial, usage, authoring-guide, diagnostics, architecture, decisions, scope.

### Fixed
- 파싱에 실패한 파일이 있으면 파일 간 검사(invariants, blueprint)를 건너뛰고 `inv.skipped-parse-errors`(info, ext)로 알린다.
  이전에는 factory.yaml 중복 키 하나가 "blueprint 없음" 계열의 거짓 오류 3건을 연쇄로 만들었다.
- `parse.duplicate-key` 메시지에서 ruamel 내부 표기(`<unicode string>`)와 중간 잘림을 제거했다.

## [0.1.0] - 2026-12-24

### Added
- OFS v0.2.0 파서: YAML(중복 키 거부, YAML 1.2)과 Markdown frontmatter, CRLF/BOM 정규화.
- 팩토리 트리 로더: SPEC §2 디렉터리 구조 발견, `@alias/name` 직접 가져오기 덮어쓰기, 심볼릭 링크 건너뛰기.
- 파일 단위 JSON Schema(2020-12) 검증. 원본 스키마 사본은 `src/sglab/ofs_schemas/`(커밋 `131a6e0`).
- SPEC §5 크로스파일 불변식(foreman, 참조 존재, 이름 유일성, requiredRepos, 스코어러 label, 벤치마크 task 일치 등).
- Blueprint 그래프 검증(end 도달성, stage 이름 유일성, 워커 포함 순환, prompt 파일 경계).
- `sglab validate` CLI(text/json 출력, `--strict`, `-v`, 종료 코드 0/1/2).
- 정상 샘플 `examples/memo-app` 과 결함별 예제 10개 `examples/broken/`.
- 스펙의 모호·누락 항목과 결정을 기록한 `docs/spec-gaps.md`.
