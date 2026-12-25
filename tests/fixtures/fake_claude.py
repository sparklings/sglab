"""테스트용 가짜 `claude`. 실제 CLI 의 JSON 출력 모양(`structured_output` 등)을 흉내 낸다.

환경 변수
- FAKE_CLAUDE_SCRIPT: JSON 파일. {"work:<stage>" | "decide:<stage>": 응답}. 응답 키:
  structured(dict), cost(float), denials(list), sleep(초), exit(코드), stderr(문자열), stdout(원문), is_error(bool)
- FAKE_CLAUDE_LOG: 있으면 호출마다 {"argv", "prompt", "cwd"} 한 줄(JSON Lines)을 덧붙인다.
"""

import json
import os
import re
import sys
import time


def main() -> int:
    prompt = sys.stdin.buffer.read().decode("utf-8")
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": sys.argv[1:], "prompt": prompt, "cwd": os.getcwd()}, ensure_ascii=False) + "\n")

    if "# 판단할 것" in prompt:
        kind, m = "decide", re.search(r"'([^']+)' 다음에", prompt)
    else:
        kind, m = "work", re.search(r"# 현재 단계: (\S+)", prompt)
    key = f"{kind}:{m.group(1) if m else '?'}"

    with open(os.environ["FAKE_CLAUDE_SCRIPT"], encoding="utf-8") as f:
        script = json.load(f)
    if key not in script:
        print(f"가짜 에이전트에 '{key}' 응답이 없습니다", file=sys.stderr)
        return 9
    resp = script[key]

    if "sleep" in resp:
        time.sleep(resp["sleep"])
    if "exit" in resp:
        print(resp.get("stderr", ""), file=sys.stderr)
        return resp["exit"]
    if "stdout" in resp:
        sys.stdout.buffer.write(resp["stdout"].encode("utf-8"))
        return 0
    structured = resp.get("structured", {"summary": "ok"})
    out = {
        "type": "result",
        "subtype": "success",
        "is_error": resp.get("is_error", False),
        "result": json.dumps(structured, ensure_ascii=False),
        "structured_output": structured,
        "total_cost_usd": resp.get("cost", 0.01),
        "duration_ms": 1200,
        "num_turns": 2,
        "session_id": "fake-session",
        "permission_denials": [
            {"tool_name": "Bash", "tool_input": {"command": c}} for c in resp.get("denials", [])
        ],
    }
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
