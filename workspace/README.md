# workspace

sglab 으로 개발하는 코드가 생기는 폴더다. 이 README 외의 내용은 git 에서 제외된다(`.gitignore`).
결과물은 요청마다 달라지며 언제든 바뀔 수 있다. **결과물 하나 = `workspace/<이름>/` 폴더 하나**(각자 git·릴리즈). 대시보드의 "결과물" 패널에서 만들고 고른다. 옛 메모 앱은 `.sglab/archive/` 에 보관했다.

- 팩토리 정의(OFS 파일)는 이 폴더에 두지 않는다. 정의는 `templates/` 를 복사해 만든 `factory/` 에 둔다.
- 결과물을 실행해 확인하는 포트는 TCP 4000 이다(대시보드의 결과물 미리보기, Flask 앱·CLI 모두 지원).
- 결과물이 생기면 이 폴더에서 `uv run pytest -q` 로 테스트하고, Flask 앱이면 `uv run flask --app app run --port 4000` 으로 연다.
