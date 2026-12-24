---
name: flask-sqlite-testing
description: Flask + SQLite 앱의 pytest 테스트를 작성하고 실행할 때 쓰는 절차.
---

# Flask + SQLite 테스트

1. 테스트마다 임시 디렉터리에 새 SQLite 파일을 만들어 격리한다(`tmp_path`). `create_app(db_path)` 에 그 경로를 넘긴다.
2. Flask `app.test_client()` 로 라우트를 호출한다.
3. SQL 은 항상 파라미터 바인딩(`?`)을 쓴다. 문자열 이어붙이기는 금지.
4. 마지막에 `pytest` 전체를 실행하고 요약을 남긴다.
