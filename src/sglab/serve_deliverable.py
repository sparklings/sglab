"""결과물(Flask 앱)을 임시 DB 로 띄워 서버 점검(D62)에 내준다. 결과물의 가상환경으로 돌린다:

    uv run --project <작업 폴더> python src/sglab/serve_deliverable.py <작업 폴더> <포트>

127.0.0.1 에만 열고, 준비되면 `SMOKE-READY <GET 경로 JSON>` 한 줄을 출력한 뒤 끝나지 않는다(sglab 이 끝낸다).
결과물의 DB 파일은 건드리지 않는다(`probe_deliverable.load_app` 이 임시 DB 로 앱을 만든다).
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from probe_deliverable import load_app  # noqa: E402


def static_get_paths(app) -> list[str]:
    """인자가 없는 GET 경로(static 제외). 루트가 있으면 맨 앞."""
    paths = sorted({r.rule for r in app.url_map.iter_rules() if "GET" in r.methods and not r.arguments and r.endpoint != "static"})
    return (["/"] if "/" in paths else []) + [p for p in paths if p != "/"]


def main() -> int:
    if len(sys.argv) != 3:
        print("사용: serve_deliverable.py <작업 폴더> <포트>", file=sys.stderr)
        return 2
    from werkzeug.serving import make_server

    app = load_app(os.path.abspath(sys.argv[1]))
    server = make_server("127.0.0.1", int(sys.argv[2]), app, threaded=True)
    print("SMOKE-READY " + json.dumps(static_get_paths(app), ensure_ascii=False), flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
