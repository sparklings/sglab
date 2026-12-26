"""마크다운을 안전한 HTML 로 바꾸는 렌더러와 이를 쓰는 화면. docs/decisions.md D47. 모든 입력은 에이전트·사람이 쓴 글이라 이스케이프가 최우선이다."""

from __future__ import annotations

import http.client
import json
import threading

import pytest
from test_jobs import Launcher, cfg

from sglab.jobs import JobManager
from sglab.md import render
from sglab.server import make_server


class TestBlocks:
    def test_headings_become_small_headings_inside_the_page(self):
        html = render("# 제목\n## 소제목\n본문")
        assert "<h3>제목</h3>" in html and "<h4>소제목</h4>" in html and "<p>본문</p>" in html

    def test_paragraph_lines_are_joined_and_blank_line_splits(self):
        html = render("첫 줄\n둘째 줄\n\n새 문단")
        assert html.count("<p>") == 2 and "첫 줄 둘째 줄" in html

    def test_bullets_and_numbers(self):
        html = render("- 가\n- 나\n\n1. 하나\n2. 둘")
        assert "<ul><li>가</li><li>나</li></ul>" in html and "<ol><li>하나</li><li>둘</li></ol>" in html

    def test_nested_list(self):
        html = render("- 상위\n  - 하위1\n  - 하위2\n- 다음")
        assert "<li>상위<ul><li>하위1</li><li>하위2</li></ul></li><li>다음</li>" in html

    def test_table(self):
        html = render("| 이름 | 값 |\n|---|---|\n| a | 1 |\n| b | 2 |")
        assert "<table>" in html and "<th>이름</th>" in html and "<td>2</td>" in html

    def test_code_fence_is_escaped_and_kept_verbatim(self):
        html = render("```python\nif a < b:\n    print('<x>')\n```")
        assert "<pre><code>" in html and "a &lt; b" in html and "&lt;x&gt;" in html and "    print" in html

    def test_unclosed_fence_still_renders_the_code(self):
        assert "<pre><code>코드\n끝" in render("```\n코드\n끝")

    def test_blockquote_and_rule(self):
        html = render("> 인용\n\n---\n끝")
        assert "<blockquote>" in html and "<hr>" in html


class TestInline:
    def test_bold_italic_code(self):
        html = render("**굵게** 와 *기울임* 와 `코드`")
        assert "<strong>굵게</strong>" in html and "<em>기울임</em>" in html and "<code>코드</code>" in html

    def test_code_span_content_is_not_interpreted(self):
        assert "<code>&lt;b&gt;**x**&lt;/b&gt;</code>" in render("`<b>**x**</b>`")

    def test_https_link_opens_safely(self):
        html = render("[문서](https://example.com/a?b=1&c=2)")
        assert 'href="https://example.com/a?b=1&amp;c=2"' in html and 'rel="noopener noreferrer"' in html and 'target="_blank"' in html

    def test_non_http_links_are_not_linked(self):
        html = render("[나쁨](javascript:alert(1)) [파일](file:///c:/x)")
        assert "<a " not in html and "javascript:alert(1)" in html  # 글자로만 남는다

    def test_images_are_not_rendered(self):
        assert "<img" not in render("![x](https://example.com/a.png)")


class TestSafety:
    @pytest.mark.parametrize("payload", [
        "<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "<a href=\"javascript:alert(1)\">x</a>",
        "- <script>x</script>", "| <b>a</b> |\n|---|\n| <i>b</i> |", "# <svg onload=alert(1)>", "> <iframe src=x>", "**<u>x</u>**",
    ])
    def test_html_in_input_is_escaped_everywhere(self, payload):
        html = render(payload)
        for tag in ("<script", "<img", "<svg", "<iframe", "<u>", "<b>", "<i>", "<a href=\"javascript"):
            assert tag not in html

    def test_huge_input_is_capped(self):
        html = render("가" * 500_000)
        assert len(html) < 300_000 and "생략" in html

    def test_empty_and_none(self):
        assert render("") == "" and render(None) == ""


class Web:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.server = make_server(tmp_path / "runs", "127.0.0.1", 0, jobs=JobManager(cfg(tmp_path), Launcher()), token="t")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path)
        r = c.getresponse()
        out = (r.status, r.read().decode("utf-8"))
        c.close()
        return out

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def web(tmp_path):
    w = Web(tmp_path)
    yield w
    w.close()


SUMMARY = "## spec 결과\n\n### 확인할 결정\n1. **카테고리**를 메모에 연결한다.\n2. <script>alert(1)</script>\n\n| 항목 | 값 |\n|---|---|\n| a | 1 |"


def make_gate_run(tmp, summary=SUMMARY):
    d = tmp / "runs" / "r1"
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({"request": "q", "root": str(tmp / "fac")}), encoding="utf-8")
    steps = [
        {"stage": "triage", "worker": "t", "chosen": "spec", "gates": {}, "run": {"summary": "triage 요약", "costUsd": 0.1}},
        {"stage": "spec", "worker": "s", "chosen": None, "gates": {}, "run": {"summary": summary, "costUsd": 0.2}},
    ]
    (d / "run.json").write_text(json.dumps({
        "status": "gate-pending", "steps": steps, "run": {"totalCostUsd": 0.3, "agentCalls": 2},
        "pendingGate": {"gate": "schema_signoff", "stage": "spec", "prompt": "스펙을 **검토**하세요.", "outputs": "approved"}}), encoding="utf-8")


class TestScreens:
    def test_gate_panel_shows_the_reviewed_stage_summary_rendered(self, web):
        make_gate_run(web.tmp)
        code, html = web.get("/runs/r1")
        assert code == 200 and "검토할 내용" in html
        assert "<h5>확인할 결정</h5>" in html and "<strong>카테고리</strong>" in html and "<table>" in html
        assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html

    def test_gate_prompt_is_rendered_too(self, web):
        make_gate_run(web.tmp)
        assert "<strong>검토</strong>" in web.get("/runs/r1")[1]

    def test_steps_are_cards_and_the_last_is_open(self, web):
        make_gate_run(web.tmp)
        html = web.get("/runs/r1")[1]
        assert html.count('class="stepcard"') == 2
        assert html.count('<details class="stepcard" open>') == 1 and "triage 요약" in html
