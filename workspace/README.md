# workspace

sglab 으로 개발하는 코드가 생기는 폴더다. 이 README 외의 내용은 git 에서 제외된다(`.gitignore`).

- 팩토리 정의(OFS 파일)는 이 폴더에 두지 않는다. 정의는 `templates/` 를 복사해 만든 `factory/` 에 둔다.
- 결과물을 실행해 확인하는 포트는 TCP 4000 이다.

## 결과물 실행하기

`sglab run` 이 만든 결과물이 이 폴더에 있을 때의 방법이다. 결과물은 요청마다 달라질 수 있다.
아래는 **현재 결과물**(Flask + SQLite 웹 앱: `app.py`, `templates/`, `tests/`, `pyproject.toml`) 기준이며, 다른 결과물이 생기면 그에 맞게 고친다.
명령은 모두 이 폴더(`workspace`)에서 실행한다.

```powershell
cd "C:\Cloud Files\sglab\workspace"
uv run flask --app app run --port 4000
```

브라우저에서 <http://127.0.0.1:4000> 을 연다. 종료는 `Ctrl+C`.

- 의존성(`flask`)은 `uv run` 이 이 폴더의 `.venv` 에 알아서 설치한다. 처음이거나 환경이 깨졌으면 `uv sync` 를 먼저 실행한다.
- 데이터는 `memo.db`(SQLite)에 저장되고, 명령을 실행한 폴더에 처음 접속할 때 만들어진다. 데이터를 지우려면 서버를 끄고 이 파일을 삭제한다(git 제외 대상).
- 화면: `/` 목록·작성, `/<번호>/edit` 수정, 목록의 삭제 버튼. 제목이 비어 있으면 저장을 거절한다(400).
- 테스트: `uv run pytest -q`
- 상위 폴더의 `.venv` 가 활성화된 터미널이면 `VIRTUAL_ENV ... does not match` 경고가 나올 수 있다. 동작에는 영향이 없다.
- 포트 4000 이 이미 쓰이면 `--port` 값을 바꾼다. 80 은 쓰지 않는다.
