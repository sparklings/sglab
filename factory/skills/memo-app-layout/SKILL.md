---
name: memo-app-layout
description: 메모 앱(Flask + SQLite, CRUD)의 가장 단순한 폴더 구조와 기본 규칙. 새로 만들거나 파일을 추가할 때 쓴다.
---

# 메모 앱 폴더 구조

작업 폴더의 루트가 프로젝트 루트다. 패키지, Blueprint, ORM 은 쓰지 않는다.

```
<작업 폴더>/
├─ app.py              Flask 앱 전부: create_app(), 라우트, SQLite 접근
├─ templates/
│  ├─ index.html       목록과 새 메모 작성 폼
│  └─ edit.html        메모 수정 폼
├─ tests/
│  └─ test_app.py      pytest
├─ pyproject.toml      의존성: flask, (dev) pytest. uv 로 관리한다
└─ memo.db             실행하면 자동으로 생기는 SQLite 파일(수동 생성 금지)
```

## 기능과 라우트 (CRUD)

| 동작 | 메서드와 경로 |
|---|---|
| 목록 보기(Read) + 작성 폼 | `GET /` |
| 만들기(Create) | `POST /create` |
| 수정 폼 | `GET /<id>/edit` |
| 수정(Update) | `POST /<id>/edit` |
| 삭제(Delete) | `POST /<id>/delete` |

처리가 끝난 `POST` 는 `redirect` 로 `/` 에 돌아간다. 없는 id 는 404.

## 데이터

테이블 하나: `memos(id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)`.
앱이 시작할 때 `CREATE TABLE IF NOT EXISTS` 로 만든다.

## 규칙

- `create_app(db_path="memo.db")` 형태의 앱 팩토리로 만든다. 테스트는 임시 경로를 넘긴다.
- SQL 은 항상 파라미터 바인딩(`?`)을 쓴다.
- 제목은 비어 있을 수 없다. 비면 폼에 안내 문구를 다시 보여 준다.
- 실행: `uv run flask --app app run --port 4000` (결과물 확인 포트는 TCP 4000).
