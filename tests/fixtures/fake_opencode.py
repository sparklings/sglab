"""테스트용 가짜 `opencode`. 실제 `opencode run --format json`(2.6.7)의 이벤트 모양을 흉내 낸다.

환경 변수
- FAKE_OPENCODE_SCRIPT: JSON 파일 {"calls": [응답, ...]}. 호출 순서대로 응답을 쓴다(이어쓰기 보정 호출 포함).
  응답 키: text(마지막 발화), tools(list[{tool,status,input,output|error}]), tokens({input,output,reasoning,cache:{read,write}}),
  cost(float), reason, exit(코드), stderr, sleep(초), error(오류 이벤트 내용), raw(원문 stdout)
- FAKE_OPENCODE_LOG: 있으면 호출마다 {"argv","message","cwd","env"} 한 줄(JSON Lines)을 덧붙인다.
  env 에는 격리 설정에 쓰는 변수만 담는다.
"""

import json
import os
import sys
import time

ENV_KEYS = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "OPENCODE_CONFIG_CONTENT", "OPENCODE_DISABLE_PROJECT_CONFIG",
            "SGLAB_OPENCODE_API_KEY")


def ev(kind: str, part: dict) -> str:
    return json.dumps({"type": kind, "timestamp": 1, "sessionID": "ses_fake", "part": part}, ensure_ascii=False)


def main() -> int:
    if "--version" in sys.argv:
        print("opencode v0.0.0-fake")
        return 0
    message = sys.stdin.buffer.read().decode("utf-8")
    log = os.environ.get("FAKE_OPENCODE_LOG")
    index = 0
    if log and os.path.exists(log):
        with open(log, encoding="utf-8") as f:
            index = sum(1 for _ in f)
    if log:
        with open(log, "a", encoding="utf-8") as f:
            env = {k: os.environ[k] for k in ENV_KEYS if k in os.environ}
            f.write(json.dumps({"argv": sys.argv[1:], "message": message, "cwd": os.getcwd(), "env": env}, ensure_ascii=False) + "\n")
    with open(os.environ["FAKE_OPENCODE_SCRIPT"], encoding="utf-8") as f:
        calls = json.load(f)["calls"]
    resp = calls[min(index, len(calls) - 1)]
    if "sleep" in resp:
        time.sleep(resp["sleep"])
    if "exit" in resp:
        print(resp.get("stderr", ""), file=sys.stderr)
        return resp["exit"]
    if "raw" in resp:
        sys.stdout.buffer.write(resp["raw"].encode("utf-8"))
        return 0
    out = [ev("step_start", {"type": "step-start"})]
    if resp.get("error"):
        out.append(json.dumps({"type": "error", "error": resp["error"]}, ensure_ascii=False))
    for i, t in enumerate(resp.get("tools", [])):
        state = {"status": t.get("status", "completed"), "input": t.get("input", {}), "title": t["tool"]}
        state["error" if t.get("status") == "error" else "output"] = t.get("error") or t.get("output", "")
        out.append(ev("tool_use", {"partID": f"prt_{index}_{i}", "type": "tool", "tool": t["tool"], "state": state}))
    out.append(ev("text", {"type": "text", "text": resp.get("text", ""), "time": {"start": 1, "end": 2}}))
    out.append(ev("step_finish", {"type": "step-finish", "reason": resp.get("reason", "stop"), "cost": resp.get("cost", 0),
                                   "tokens": resp.get("tokens", {"input": 100, "output": 20, "reasoning": 3, "cache": {"read": 5, "write": 2}})}))
    sys.stdout.buffer.write(("\n".join(out) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
