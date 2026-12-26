---
name: web-app-layout
description: 작은 웹 앱(Flask + SQLite)의 가장 단순한 폴더 구조와 기본 규칙. 결과물이 무엇이든(목록·할 일·예약·재고 등) 새로 만들거나 파일을 추가할 때 쓴다.
---

# 웹 앱 폴더 구조

작업 폴더의 루트가 프로젝트 루트다. 패키지, Blueprint, ORM 은 쓰지 않는다.
결과물은 요청마다 다르다. 아래의 `<항목>` 은 요청이 다루는 대상(할 일, 예약, 상품 …)으로 바꿔 읽는다.

```
<작업 폴더>/
├─ app.py              Flask 앱 전부: create_app(), 라우트, SQLite 접근
├─ templates/          화면(Jinja). 요청이 필요로 하는 만큼만 만든다
├─ tests/
│  └─ test_app.py      pytest
├─ pyproject.toml      의존성: flask, (dev) pytest. uv 로 관리한다
└─ <이름>.db           실행하면 자동으로 생기는 SQLite 파일(수동 생성 금지)
```

## 라우트

요청이 정한 기능만 만든다. 화면 중심 CRUD 라면 다음처럼 짠다(API 라면 같은 뼈대에 JSON 응답).

| 동작 | 메서드와 경로 |
|---|---|
| 목록 보기 + 작성 폼 | `GET /` |
| 만들기 | `POST /<항목 복수형>` 또는 `POST /create` |
| 수정·삭제 | `POST /<id>/edit`, `POST /<id>/delete` |

처리가 끝난 화면용 `POST` 는 `redirect` 로 돌아간다. 없는 id 는 404.

## 데이터

항목마다 테이블을 하나 두고, 앱이 시작할 때 `CREATE TABLE IF NOT EXISTS` 로 만든다.
기존 결과물이 있으면 **그 스키마를 존중한다**(바꿀 때는 기존 DB 를 어떻게 이어받을지 spec 에 적는다).

## 규칙

- `create_app(db_path="<이름>.db")` 형태의 앱 팩토리로 만든다. 테스트와 sglab 의 점검은 임시 경로를 넘긴다.
- SQL 은 항상 파라미터 바인딩(`?`)을 쓴다.
- 필수 입력이 비면 폼에 안내 문구를 다시 보여 주거나 400 으로 답한다.
- 실행: `uv run flask --app app run --port 4000` (결과물 확인 포트는 TCP 4000).
- 웹 앱이 아닌 결과물(명령줄 도구·스크립트)에는 이 구조를 쓰지 않는다.
