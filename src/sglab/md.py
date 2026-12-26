"""마크다운을 안전한 HTML 로 바꾼다. docs/decisions.md D47.

에이전트 요약·SPEC.md·게이트 설명은 에이전트나 사람이 쓴 글이라 신뢰하지 않는다. 그래서 **모든 글자를 먼저 이스케이프**하고,
우리가 만드는 태그(제목·목록·표·코드·강조·링크)만 덧붙인다. 원문 HTML 은 통과시키지 않고, 링크는 http(s) 만 걸며, 이미지는 그리지 않는다.
지원: `#` 제목, 문단, `-*+`/`1.` 목록(들여쓰기 중첩), 표, 코드 울타리, 인용, 구분선, **굵게**, *기울임*, `코드`, [링크](https://...).
"""

from __future__ import annotations

import html
import re

MAX_CHARS = 200_000
_MAX_QUOTE_DEPTH = 3

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_HR = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])")
_LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\((https?://[^)\s]+)\)")


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _inline(text: str) -> str:
    out = []
    for i, part in enumerate(re.split(r"(`[^`\n]+`)", text)):
        if i % 2:
            out.append(f"<code>{esc(part[1:-1])}</code>")  # 코드 안은 해석하지 않는다
            continue
        t = esc(part)
        t = _BOLD.sub(r"<strong>\1</strong>", t)
        t = _ITALIC.sub(r"<em>\1</em>", t)
        t = _LINK.sub(r'<a href="\2" target="_blank" rel="noopener noreferrer">\1</a>', t)
        out.append(t)
    return "".join(out)


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def _starts_block(line: str, nxt: str | None) -> bool:
    s = line.strip()
    return bool(s.startswith("```") or _HEADING.match(s) or _HR.match(line) or _ITEM.match(line) or s.startswith(">")
                or ("|" in s and nxt is not None and _SEP.match(nxt)))


def _build_list(items: list[tuple[int, str, str]], i: int, base: int) -> tuple[str, int]:
    tag = items[i][1]
    parts = [f"<{tag}>"]
    while i < len(items) and items[i][0] == base and items[i][1] == tag:
        parts.append(f"<li>{_inline(items[i][2])}")
        i += 1
        if i < len(items) and items[i][0] > base:
            sub, i = _build_list(items, i, items[i][0])
            parts.append(sub)
        parts.append("</li>")
    parts.append(f"</{tag}>")
    return "".join(parts), i


def _blocks(lines: list[str], depth: int = 0) -> str:
    out: list[str] = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        nxt = lines[i + 1] if i + 1 < n else None
        if not stripped:
            i += 1
        elif stripped.startswith("```"):
            i += 1
            code = []
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1  # 닫는 울타리(없으면 끝까지가 코드)
            out.append(f"<pre><code>{esc(chr(10).join(code))}</code></pre>")
        elif m := _HEADING.match(stripped):
            level = min(len(m.group(1)) + 2, 6)  # 쪽 제목(h1·h2)보다 작게 둔다
            out.append(f"<h{level}>{_inline(m.group(2))}</h{level}>")
            i += 1
        elif _HR.match(line):
            out.append("<hr>")
            i += 1
        elif "|" in stripped and nxt is not None and _SEP.match(nxt):
            head = _cells(line)
            i += 2
            rows = []
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            body = "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in rows)
            out.append("<table><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + f"</tr>{body}</table>")
        elif stripped.startswith(">") and depth < _MAX_QUOTE_DEPTH:
            quote = []
            while i < n and lines[i].strip().startswith(">"):
                quote.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append(f"<blockquote>{_blocks(quote, depth + 1)}</blockquote>")
        elif _ITEM.match(line):
            items: list[tuple[int, str, str]] = []
            while i < n:
                m = _ITEM.match(lines[i])
                if m:
                    items.append((len(m.group(1).expandtabs(4)), "ol" if m.group(2)[0].isdigit() else "ul", m.group(3)))
                    i += 1
                elif lines[i].strip() and lines[i][:1].isspace() and items:  # 들여쓴 이어지는 줄은 앞 항목에 붙인다
                    items[-1] = (items[-1][0], items[-1][1], items[-1][2] + " " + lines[i].strip())
                    i += 1
                elif not lines[i].strip() and i + 1 < n and _ITEM.match(lines[i + 1]):
                    i += 1  # 항목 사이 빈 줄은 같은 목록으로 본다
                else:
                    break
            j = 0
            while j < len(items):
                chunk, j = _build_list(items, j, items[j][0])
                out.append(chunk)
        else:
            para = [stripped]
            i += 1
            while i < n and lines[i].strip() and not _starts_block(lines[i], lines[i + 1] if i + 1 < n else None):
                para.append(lines[i].strip())
                i += 1
            out.append(f"<p>{_inline(' '.join(para))}</p>")
    return "".join(out)


def render(text: object) -> str:
    if not text:
        return ""
    s = str(text)
    cut = len(s) > MAX_CHARS
    s = s[:MAX_CHARS].replace("\r\n", "\n").replace("\r", "\n")
    result = _blocks(s.split("\n"))
    return result + ('<p class="mut">… 너무 길어 이후는 생략했습니다.</p>' if cut else "")
