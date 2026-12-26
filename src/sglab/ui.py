"""대시보드와 웹 UI 의 HTML. docs/decisions.md D39, D40.

화면은 서버 렌더링 + `<form>` + 메타 새로고침이고, JavaScript 는 키보드 단축키용 작은 파일(`KEYS_JS`, `/static/keys.js`) 하나뿐이다(D55).
인라인 스크립트는 쓰지 않는다. 화면에 나오는 모든 값은 에이전트·사용자가 쓴 글일 수 있으므로
`esc` 로 이스케이프한다. 응답은 CSP(`default-src 'none'`)로도 막는다(server.py).
"""

from __future__ import annotations

import html
import json

from .md import render as render_md
from .metrics import RECENT, compute_alerts, compute_metrics

STYLE = """
:root{color-scheme:light dark;--bg:#f6f7f9;--fg:#1c2330;--mut:#667085;--card:#fff;--line:#e3e6eb;--acc:#2f5fd0;--ok:#1a7f4b;--bad:#b42318;--warn:#b54708}
@media(prefers-color-scheme:dark){:root{--bg:#10141b;--fg:#e6e9ef;--mut:#98a2b3;--card:#181e28;--line:#2a3342;--acc:#7da2ff;--ok:#4cc38a;--bad:#ff8a7a;--warn:#f0a35e}}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 system-ui,"Malgun Gothic",sans-serif;background:var(--bg);color:var(--fg)}
header{padding:14px 24px;border-bottom:1px solid var(--line);background:var(--card);display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header h1{font-size:18px;margin:0}header a{color:var(--acc);text-decoration:none}main{padding:20px 24px;max-width:1200px;margin:0 auto}
h2{font-size:15px;margin:26px 0 10px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px}.card b{display:block;font-size:22px}.card span{color:var(--mut);font-size:12px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden}
th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}th{font-size:12px;color:var(--mut);background:var(--bg)}
tr:last-child td{border-bottom:0}.mut{color:var(--mut)}.num{text-align:right;white-space:nowrap}.path{font-size:12px;color:var(--mut)}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;border:1px solid var(--line)}
.completed{color:var(--ok);border-color:var(--ok)}.running{color:var(--acc);border-color:var(--acc)}.gate-pending{color:var(--warn);border-color:var(--warn)}
.failed,.cancelled,.interrupted,.incomplete,.cost-limit,.verify-failed,.review-limit,.blocked,.agent-error,.agent-timeout,.step-limit,.invalid-choice,.resume-mismatch,.agent-not-found{color:var(--bad);border-color:var(--bad)}
.diff{font:12px/1.5 ui-monospace,Consolas,monospace;white-space:pre-wrap;word-break:break-all;margin:0;padding:8px;background:#fafafa;border:1px solid var(--line);border-radius:6px;overflow-x:auto}.diff .add{background:#e6f6e6;display:block}.diff .del{background:#fbe9e7;display:block}.diff .hunk{color:#6a5acd;display:block}
.bar{height:6px;background:var(--acc);border-radius:3px;min-width:1px}.panel{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px;margin-bottom:12px}
textarea,input[type=text]{width:100%;padding:8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg);font:inherit}
button{padding:7px 14px;border:0;border-radius:6px;background:var(--acc);color:#fff;font:inherit;cursor:pointer}button.sec{background:transparent;color:var(--acc);border:1px solid var(--acc)}
.btn{display:inline-block;padding:7px 14px;border-radius:6px;background:var(--acc);color:#fff;text-decoration:none}
.alerts{padding:10px 14px;border-radius:6px;background:var(--card);border:1px solid var(--bad);margin-bottom:14px}.alerts ul{margin:6px 0 0;padding-left:18px}
.trend{display:flex;gap:6px;align-items:flex-end;height:70px}.tbar{flex:1;height:100%;display:flex;align-items:flex-end}.tbar i{display:block;width:100%;border-radius:3px 3px 0 0}.tbar i.ok{background:var(--ok)}.tbar i.bad{background:var(--bad)}
tr.canceled td{color:var(--mut);text-decoration:line-through}form.inline{display:inline}
.flash{padding:9px 12px;border-radius:6px;background:var(--card);border:1px solid var(--warn);margin-bottom:14px}.warn{color:var(--warn);font-size:12px}

.flow{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 4px;padding:0;list-style:none}
.step{flex:1 1 110px;min-width:96px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);position:relative}
.step b{display:block;font-size:13px}.step span{font-size:11px;color:var(--mut)}
.step.done{border-color:var(--ok)}.step.done b::before{content:"✓ ";color:var(--ok)}
.step.current{border-color:var(--acc);box-shadow:0 0 0 2px var(--acc);background:color-mix(in srgb,var(--acc) 10%,var(--card))}
.step.current b::before{content:"▶ ";color:var(--acc)}
.step.todo,.step.skipped{opacity:.55;border-style:dashed}
.action{display:flex;gap:12px;align-items:center;flex-wrap:wrap;padding:12px 14px;border-radius:8px;border:1px solid var(--line);background:var(--card);margin:6px 0 10px;font-size:15px}
.action .lbl{font-size:12px;font-weight:600;letter-spacing:.02em;padding:2px 8px;border-radius:10px;border:1px solid currentColor}
.action.gate{border-color:var(--warn);background:color-mix(in srgb,var(--warn) 12%,var(--card))}.action.gate .lbl{color:var(--warn)}
.action.running .lbl{color:var(--acc)}.action.done .lbl{color:var(--ok)}
.action.failed,.action.stopped{border-color:var(--bad)}.action.failed .lbl,.action.stopped .lbl{color:var(--bad)}
.meta{color:var(--mut);font-size:12px}
.gate .feedback{margin-top:12px}.gate .feedback button{margin-top:6px}.planedit{margin-top:12px}
textarea.code{font:13px/1.6 ui-monospace,Consolas,monospace;min-height:320px;white-space:pre;overflow:auto}
.md{line-height:1.75;font-size:15px;word-break:break-word}.md h3{font-size:18px;margin:18px 0 8px;padding-bottom:4px;border-bottom:1px solid var(--line)}
.md h4{font-size:16px;margin:16px 0 6px}.md h5,.md h6{font-size:14px;margin:12px 0 4px;color:var(--mut)}.md p{margin:8px 0}
.md ul,.md ol{margin:6px 0;padding-left:24px}.md li{margin:3px 0}.md hr{border:0;border-top:1px solid var(--line);margin:14px 0}
.md code{background:var(--bg);border:1px solid var(--line);border-radius:4px;padding:1px 5px;font-size:13px}
.md pre{max-height:420px}.md pre code{border:0;padding:0;background:none}
.md blockquote{margin:8px 0;padding:2px 12px;border-left:3px solid var(--acc);color:var(--mut)}
.md table{margin:10px 0;font-size:14px}.md th,.md td{border:1px solid var(--line)}
.stepcard{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:8px 0;padding:0 14px}
.stepcard>summary{padding:10px 0;cursor:pointer;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap;list-style:none}
.stepcard>summary::-webkit-details-marker{display:none}.stepcard>summary::before{content:"▸";color:var(--acc)}.stepcard[open]>summary::before{content:"▾"}
.stepcard .num{display:inline-block;min-width:22px;text-align:center;background:var(--bg);border-radius:10px;font-size:12px}
.stepcard[open]>summary{border-bottom:1px solid var(--line);margin-bottom:6px}.gatenote{color:var(--warn);margin:6px 0}
pre{background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:10px;overflow:auto;max-height:340px;white-space:pre-wrap;word-break:break-word;font-size:12px}
.act{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:6px 0;padding:0 12px}.act>summary{padding:8px 0}.act.thinking{opacity:.8}.act.result pre{max-height:200px}
details summary{cursor:pointer;color:var(--acc)}a{color:var(--acc)}.row{display:flex;gap:8px;align-items:center}.row input{flex:1}
"""


SCRIPT_TAG = '<script src="/static/keys.js" defer></script>'
FOCUS_STYLE = """
:focus-visible{outline:3px solid var(--acc);outline-offset:2px;border-radius:4px}
.kbd{display:inline-block;min-width:18px;padding:0 5px;border:1px solid var(--line);border-bottom-width:2px;border-radius:4px;background:var(--bg);font:12px ui-monospace,Consolas,monospace;text-align:center}
.hint{color:var(--mut);font-size:12px}
.keyhelp{position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:10}
.keyhelp>div{background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:10px;padding:18px 22px;max-width:460px;width:90%}
.keyhelp h2{margin:0 0 10px}.keyhelp dl{display:grid;grid-template-columns:auto 1fr;gap:6px 14px;margin:0}.keyhelp dd{margin:0}
.decisions{border:1px solid var(--warn);background:color-mix(in srgb,var(--warn) 12%,var(--card));border-radius:8px;padding:8px 12px;margin:8px 0}.decisions ul{margin:6px 0 0;padding-left:20px}
.stepcard.kfocus,.gate.kfocus{box-shadow:0 0 0 2px var(--acc)}
"""

# 키보드 단축키. 서버에 아무것도 보내지 않고(네트워크·eval·innerHTML 없음) 화면의 링크·버튼을 누르거나 포커스만 옮긴다.
KEYS_JS = r"""(function () {
  'use strict';
  var HELP = [
    ['?', '이 도움말 열기/닫기'], ['h', '처음 화면'], ['s', '설정'], ['/', '새 요청 입력칸으로'],
    ['n', '다음 응답 대기 게이트로'], ['a', '게이트 승인(확인창)'], ['r', '수정 요청·거부 사유 입력칸으로'],
    ['j / k', '다음 / 이전 단계로'], ['o', '단계 펼치기/접기'], ['Ctrl+Enter', '입력칸에서 폼 보내기'], ['Esc', '입력칸 벗어나기·닫기']
  ];
  function typing(el) {
    return el && (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT' || el.tagName === 'SELECT' || el.isContentEditable);
  }
  function all(sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); }
  function go(path) { window.location.href = path; }
  function gateOf(el) { return el && el.closest ? el.closest('.gate') : null; }
  function currentGate() {
    var g = gateOf(document.activeElement);
    if (g) { return g; }
    var gs = all('.gate');
    return gs.length === 1 ? gs[0] : null;
  }
  function mark(el) {
    all('.kfocus').forEach(function (x) { x.classList.remove('kfocus'); });
    if (el) { el.classList.add('kfocus'); }
  }
  var gateIdx = -1;
  function nextGate() {
    var gs = all('.gate');
    if (!gs.length) { return; }
    gateIdx = (gateIdx + 1) % gs.length;
    var g = gs[gateIdx];
    var b = g.querySelector('[data-key="approve"]');
    mark(g);
    g.scrollIntoView({block: 'center'});
    if (b) { b.focus(); }
  }
  function approve() {
    var g = currentGate();
    if (!g) { nextGate(); return; }
    var b = g.querySelector('[data-key="approve"]');
    if (!b) { return; }
    var name = (g.querySelector('b') || {}).textContent || '이 게이트';
    if (window.confirm(name + ' 를 승인할까요?')) { b.click(); }
  }
  function feedback() {
    var g = currentGate();
    var t = g ? g.querySelector('[data-key="feedback"]') : document.querySelector('[data-key="feedback"]');
    if (t) { t.focus(); }
  }
  var stepIdx = -1;
  function moveStep(d) {
    var cs = all('.stepcard');
    if (!cs.length) { return; }
    var cur = cs.indexOf(document.activeElement && document.activeElement.closest('.stepcard'));
    stepIdx = cur >= 0 ? cur : stepIdx;
    stepIdx = Math.max(0, Math.min(cs.length - 1, stepIdx + d));
    var c = cs[stepIdx];
    mark(c);
    var sm = c.querySelector('summary');
    if (sm) { sm.focus(); }
    c.scrollIntoView({block: 'nearest'});
  }
  function toggle() {
    var c = document.activeElement && document.activeElement.closest ? document.activeElement.closest('details') : null;
    if (c) { c.open = !c.open; }
  }
  function el(tag, text, cls) {
    var e = document.createElement(tag);
    if (text) { e.textContent = text; }
    if (cls) { e.className = cls; }
    return e;
  }
  var helpBox = null;
  function toggleHelp() {
    if (helpBox) { helpBox.remove(); helpBox = null; return; }
    helpBox = el('div', '', 'keyhelp');
    helpBox.setAttribute('role', 'dialog');
    helpBox.setAttribute('aria-label', '키보드 단축키');
    var box = el('div');
    box.appendChild(el('h2', '키보드 단축키'));
    var dl = el('dl');
    HELP.forEach(function (row) {
      var dt = el('dt'); dt.appendChild(el('span', row[0], 'kbd'));
      dl.appendChild(dt); dl.appendChild(el('dd', row[1]));
    });
    box.appendChild(dl);
    var close = el('button', '닫기 (Esc)'); close.type = 'button'; close.addEventListener('click', toggleHelp);
    box.appendChild(el('p', '')); box.appendChild(close);
    helpBox.appendChild(box);
    helpBox.addEventListener('click', function (e) { if (e.target === helpBox) { toggleHelp(); } });
    document.body.appendChild(helpBox);
    close.focus();
  }
  document.addEventListener('keydown', function (e) {
    var t = e.target;
    if (e.key === 'Escape') {
      if (helpBox) { toggleHelp(); } else if (typing(t)) { t.blur(); }
      return;
    }
    if (typing(t)) {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && t.form) {
        e.preventDefault();
        if (t.form.reportValidity()) { if (t.form.requestSubmit) { t.form.requestSubmit(); } else { t.form.submit(); } }
      }
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey) { return; }
    var k = e.key, used = true;
    if (k === '?') { toggleHelp(); }
    else if (helpBox) { used = false; }
    else if (k === 'h') { go('/'); }
    else if (k === 's') { go('/settings'); }
    else if (k === '/') { var r = document.querySelector('[data-key="request"]'); if (r) { r.focus(); } else { used = false; } }
    else if (k === 'n') { nextGate(); }
    else if (k === 'a') { approve(); }
    else if (k === 'r') { feedback(); }
    else if (k === 'j') { moveStep(1); }
    else if (k === 'k') { moveStep(-1); }
    else if (k === 'o') { toggle(); }
    else { used = false; }
    if (used) { e.preventDefault(); }
  });
})();
"""


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def money(value: object) -> str:
    try:
        return f"${float(value):.4f}"
    except (TypeError, ValueError):
        return "-"


def badge(status: str, running: bool = False) -> str:
    label = "running" if running else status
    return f'<span class="badge {esc(label)}">{esc(label)}</span>'


def page(title: str, body: str, *, refresh: int | None = None) -> str:
    meta = f'<meta http-equiv="refresh" content="{int(refresh)}">' if refresh else ""
    return (
        f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"{meta}<title>{esc(title)}</title><style>{STYLE}{FOCUS_STYLE}</style>{SCRIPT_TAG}</head><body>{body}</body></html>"
    )


def _header(control: bool) -> str:
    mode = "실행 제어 켜짐" if control else "읽기 전용"
    return (f'<header><h1><a href="/">sglab 팩토리</a></h1><span class="mut">로컬 전용 · {esc(mode)}</span>'
            '<span style="flex:1"></span><span class="hint"><span class="kbd">?</span> 단축키</span><a href="/settings">설정</a><a href="/api/runs">API</a></header>')


def _flash(msg: str | None) -> str:
    return f'<div class="flash">{esc(msg)}</div>' if msg else ""


def _stats(runs: list[dict], releases: list[dict]) -> str:
    done = [r for r in runs if r["status"] == "completed"]
    total = sum(float(r.get("cost") or 0) for r in runs)
    avg = sum(float(r.get("cost") or 0) for r in done) / len(done) if done else 0
    looped = sum(1 for r in done if r.get("loops"))
    cards = [
        (len(runs), "실행"), (len(done), "완료"), (len(runs) - len(done), "중단·진행·대기"),
        (money(total), "누적 비용"), (money(avg) if done else "-", "완료 평균 비용"),
        (f"{looped}/{len(done)}" if done else "-", "되돌림이 있던 완료"), (len(releases), "릴리즈"),
    ]
    return '<div class="cards">' + "".join(f'<div class="card"><b>{esc(v)}</b><span>{esc(k)}</span></div>' for v, k in cards) + "</div>"


def _alerts_banner(runs: list[dict]) -> str:
    """최근 실행 중 실패로 멈춘 것을 화면 맨 위에 알린다(D61). 모두 이스케이프한다."""
    alerts = compute_alerts(runs)
    if not alerts:
        return ""
    items = "".join(
        f'<li><a href="/runs/{esc(a["runId"])}">{esc(a["runId"])}</a> {badge(a["status"])} {esc(a["hint"])}'
        + (f'<div class="path">{esc(a["detail"])}</div>' if a["detail"] else "") + "</li>"
        for a in alerts
    )
    return f'<div class="alerts"><b>주의가 필요한 실행 {len(alerts)}건</b> <span class="mut">(최근 {RECENT}개 중)</span><ul>{items}</ul></div>'


def _ratio_text(r: dict) -> str:
    return "-" if not r["of"] else f'{r["count"]}/{r["of"]} ({round(r["count"] / r["of"] * 100)}%)'


def _metrics_section(runs: list[dict]) -> str:
    m = compute_metrics(runs)
    if not m["runs"]:
        return ""
    cards = [
        (_ratio_text(m["completion"]), "완료율(끝난 실행 중)"), (_ratio_text(m["reviewRejection"]), "리뷰 수정 요청이 있던 실행"),
        (_ratio_text(m["verifyFailure"]), "verify 실패가 있던 실행"), (_ratio_text(m["regressionWarning"]), "회귀 경고가 있던 실행"),
        (m["failedCallRuns"], "실패한 호출이 있던 실행"),
    ]
    trend = m["costTrend"]
    top = max((t["cost"] for t in trend), default=0) or 1
    bars = "".join(
        f'<a class="tbar" href="/runs/{esc(t["id"])}" title="{esc(t["id"])} {esc(t["status"])} {money(t["cost"])}">'
        f'<i style="height:{max(3, round(t["cost"] / top * 100))}%" class="{"ok" if t["status"] == "completed" else "bad"}"></i></a>'
        for t in trend
    )
    legacy = f'<p class="mut">스키마 버전이 없는 옛 기록 {m["legacyRecords"]}건(일부 지표가 비어 있을 수 있음)</p>' if m["legacyRecords"] else ""
    return (
        "<h2>운영 지표</h2><div class=\"cards\">" + "".join(f'<div class="card"><b>{esc(v)}</b><span>{esc(k)}</span></div>' for v, k in cards) + "</div>"
        f'<h2>실행별 비용 추이 <span class="mut">(최근 {len(trend)}개, 오래된 것부터, 초록=완료)</span></h2><div class="trend">{bars}</div>{legacy}'
    )


def _model_warning(model_unset: bool) -> str:
    if not model_unset:
        return ""
    return ('<p class="warn"><b>모델이 지정되지 않았습니다.</b> CLI 기본 모델로 실행되며 가장 비싼 모델일 수 있습니다(같은 요청이 3~4배 비싼 일이 있었다). '
            "<code>sglab serve --control --model ...</code> 나 설정의 활성 프로필에 모델을 정하세요.</p>")


def _project_panel(view: dict | None, control: bool, token: str) -> str:
    """결과물(프로젝트) 고르기·만들기(D69). 목록을 쓰지 않는 모드면 아무것도 그리지 않는다."""
    if not view or not view.get("enabled"):
        return ""
    cur, items = view.get("current"), view.get("projects") or []
    rows = "".join(
        f'<tr class="{"cur" if p["name"] == cur else ""}"><td>{"▶ " if p["name"] == cur else ""}{esc(p["name"])}</td><td>{esc(p.get("release") or "릴리즈 없음")}</td>'
        f'<td>' + (f'<span class="warn">커밋되지 않은 변경 {esc(p["leftovers"])}개(이전 실행의 흔적일 수 있음)</span>' if p.get("leftovers") else "–") + "</td>"
        + (f'<td><form method="post" action="/ui/projects/select" class="inline"><input type="hidden" name="token" value="{esc(token)}">'
           f'<input type="hidden" name="name" value="{esc(p["name"])}"><button type="submit" class="sec">고르기</button></form></td>' if control and p["name"] != cur else "<td></td>")
        + "</tr>" for p in items
    )
    table = f"<table><tr><th>결과물</th><th>최신 릴리즈</th><th>상태</th><th></th></tr>{rows}</table>" if items else '<p class="mut">아직 결과물이 없습니다.</p>'
    create = ""
    if control:
        create = (f'<form method="post" action="/ui/projects/create" class="inline"><input type="hidden" name="token" value="{esc(token)}">'
                  '<input type="text" name="name" maxlength="40" pattern="[a-z0-9][a-z0-9_-]*" required placeholder="새 결과물 이름(예: blog)"> <button type="submit">만들기</button></form>')
    return f'<h2>결과물</h2><div class="panel">{table}{create}<p class="mut">결과물마다 폴더(workspace/&lt;이름&gt;)·git·릴리즈가 따로 있고, 에이전트는 요청한 결과물 폴더 안에서만 일합니다.</p></div>'


def _new_request_form(token: str, workdir: str, model_unset: bool = False, projects: dict | None = None) -> str:
    enabled = bool(projects and projects.get("enabled"))
    if enabled and not projects.get("current"):
        return '<h2>새 요청</h2><div class="panel"><p class="warn">먼저 결과물을 만드세요(위 "결과물" 에서 이름을 정해 만들기).</p></div>'
    project = f'<input type="hidden" name="project" value="{esc(projects["current"])}">' if enabled else ""
    return (
        '<h2>새 요청</h2><div class="panel"><form method="post" action="/ui/run">'
        f'<input type="hidden" name="token" value="{esc(token)}">{project}'
        '<textarea name="request" data-key="request" rows="3" maxlength="4000" required placeholder="예: 목록 화면 맨 위에 전체 항목 개수를 표시해줘"></textarea>'
        '<p class="warn">에이전트가 <b>사용자 계정 권한</b>으로 작업 폴더에서 실행되며 비용이 듭니다(격리 없음). '
        f"작업 폴더: {esc(workdir)}</p>"
        + _model_warning(model_unset) +
        '<button type="submit">실행 시작</button></form></div>'
    )


def _decisions_block(gate: dict) -> str:
    """에이전트가 요청의 충돌·모호함을 혼자 해석한 내용(N7). 사람이 승인 전에 반드시 보게 강조한다."""
    items = gate.get("decisions") or []
    if not items:
        return ""
    lis = "".join(f"<li>{esc(d)}</li>" for d in items)
    return (f'<div class="decisions"><b>⚠ 사람이 확인할 해석</b> <span class="mut">(요청이 충돌하거나 모호해 에이전트가 정했습니다. '
            f'의도와 다르면 수정 요청으로 알려 주세요)</span><ul>{lis}</ul></div>')


def _gate_form(token: str, run_id: str, gate: dict, plan: dict | None = None) -> str:
    """승인 버튼, 수정 요청(피드백) 폼, 계획 문서를 직접 고치는 폼(D48)."""
    tok = f'<input type="hidden" name="token" value="{esc(token)}">'
    action = f'/ui/runs/{esc(run_id)}/gate'
    blocked = gate.get("gate") == "blocked"  # 에이전트가 막혔다고 보고한 게이트(D58): 승인=그대로 다시, 글=지시, abort=중단
    revise = "revise" in str(gate.get("outputs", ""))
    prefix = '<input type="hidden" name="prefix" value="revise: ">' if revise else ""
    html_ = (
        '<div class="panel gate">'
        f'<b>{esc(gate.get("gate"))}</b> <span class="mut">(stage {esc(gate.get("stage"))}, 실행 <a href="/runs/{esc(run_id)}">{esc(run_id)}</a>'
        + (f', 대기 시작 {esc(gate["waitingSince"])}' if gate.get("waitingSince") else "") + ')</span>'
        f'{_decisions_block(gate)}<div class="md">{render_md(gate.get("prompt"))}</div><p class="mut">기대하는 응답: {esc(gate.get("outputs"))}</p>'
        f'<form method="post" action="{action}" style="display:inline">{tok}<input type="hidden" name="answer" value="approved">'
        f'<button type="submit" data-key="approve" title="단축키 a">{"↻ 그대로 다시 시도" if blocked else "✓ 승인"}</button></form>'
        f'<form method="post" action="{action}" class="feedback">{tok}{prefix}'
        f'<textarea name="answer" data-key="feedback" rows="3" maxlength="2000" required placeholder="{"막힌 문제를 푸는 방법을 적어 보내면 이 단계를 다시 합니다" if blocked else "고칠 점을 적어 보내면 이 단계를 다시 합니다" if revise else "거부 사유를 적으세요"}"></textarea>'
        f'<button type="submit" class="sec">{"지시 보내고 다시 시도" if blocked else "수정 요청 보내기" if revise else "거부하기"}</button></form>'
        + ("".join(f'<form method="post" action="{action}" style="display:inline">{tok}<input type="hidden" name="answer" value="approved {b}">'
                   f'<button type="submit" class="sec" title="버전 올림을 직접 지정">✓ 승인 ({b})</button></form>' for b in ("patch", "minor"))
           if gate.get("gate") == "release_signoff" else "")
        + (f'<form method="post" action="{action}" style="display:inline">{tok}<input type="hidden" name="answer" value="abort">'
           '<button type="submit" class="sec">중단하기</button></form>' if blocked else "")
    )
    if plan:
        html_ += (
            f'<details class="planedit"><summary>{esc(plan["file"])} 를 직접 고치기</summary>'
            f'<form method="post" action="/ui/runs/{esc(run_id)}/plan">{tok}'
            f'<textarea name="content" rows="26" class="code" spellcheck="false" required>{esc(plan["content"])}</textarea>'
            f'<p class="mut">저장하면 작업 폴더의 {esc(plan["file"])} 를 이 내용으로 바꾸고(원본과의 차이는 기록에 남음) 곧바로 승인합니다. '
            '이후 단계의 에이전트는 수정본을 따릅니다.</p>'
            '<button type="submit">수정본 저장하고 승인</button></form></details>'
        )
    elif gate.get("stage") == "spec":
        html_ += f'<p class="mut"><a href="/runs/{esc(run_id)}">실행 화면</a>에서 SPEC.md 를 직접 고칠 수 있습니다.</p>'
    return html_ + "</div>"


def _gates_section(gates: list[dict], control: bool, token: str) -> str:
    if not gates:
        return ""
    if not control:
        items = "".join(f'<li><a href="/runs/{esc(g["runId"])}">{esc(g["runId"])}</a> · {esc(g["gate"])} (stage {esc(g["stage"])})</li>' for g in gates)
        return f"<h2>응답을 기다리는 게이트</h2><div class=\"panel\"><ul>{items}</ul><p class=\"mut\">읽기 전용 모드입니다. 터미널에서 이어하세요.</p></div>"
    return "<h2>응답을 기다리는 게이트</h2>" + "".join(_gate_form(token, g["runId"], g) for g in gates)


def _models_text(r: dict) -> str:
    used = ", ".join(m["model"] for m in (r.get("models") or []))
    return used + ("" if r.get("model") or not used else " (미지정, CLI 기본)") if used else (r.get("model") or "기본")


def _models_cell(r: dict) -> str:
    """실행이 실제로 쓴 모델(D67). 모델을 정하지 않았으면 CLI 기본 모델이었다는 표시를 붙인다."""
    models = r.get("models") or []
    if not models:
        return "<td>–</td>"
    names = "<br>".join(f"{esc(m['model'])} <span class=\"mut\">{money(m['costUsd'])}</span>" for m in models[:3])
    more = f' <span class="mut">외 {len(models) - 3}</span>' if len(models) > 3 else ""
    flag = "" if r.get("model") else '<div class="path">기본 모델(미지정)</div>'
    return f'<td class="path">{names}{more}{flag}</td>'


def _runs_table(runs: list[dict]) -> str:
    if not runs:
        return '<p class="mut">아직 실행 기록이 없습니다.</p>'
    top = max((float(r.get("cost") or 0) for r in runs), default=0) or 1
    rows = []
    for r in runs:
        width = max(1, round(float(r.get("cost") or 0) / top * 100))
        extra = " · ".join(x for x in (r.get("release"), r.get("tag")) if x)
        rows.append(
            f'<tr><td><a href="/runs/{esc(r["id"])}">{esc(r["id"])}</a><div class="path">{esc(r.get("project") or "")}{" · " if r.get("project") else ""}{esc(r["request"][:60])}</div></td>'
            f'<td>{badge(r["status"], r.get("running", False))}' + (f'<div class="path">지금: {esc(r["current"])}</div>' if r.get("current") else "") + "</td>"
            f'<td class="num">{money(r.get("cost"))}<div class="bar" style="width:{width}%"></div></td>'
            f'<td class="num">{esc(r.get("calls"))}</td><td class="num">{esc(r.get("loops"))}</td>'
            + _models_cell(r) +
            f'<td class="path">{esc(" → ".join(r.get("path") or []))}<div>{esc(extra)}</div></td></tr>'
        )
    return ('<table><tr><th>실행</th><th>상태</th><th class="num">비용</th><th class="num">호출</th><th class="num">되돌림</th><th>모델</th><th>경로 · 산출물</th></tr>'
            + "".join(rows) + "</table>")


_RELEASE_STATES = {"latest": "최신", "released": "이전", "canceled": "취소됨"}


def _release_cancel_form(token: str, version: str) -> str:
    """최신 릴리즈 취소(D64). 확인 체크를 해야 보낼 수 있다."""
    tok = f'<input type="hidden" name="token" value="{esc(token)}">'
    return (f'<form method="post" action="/ui/release/cancel" class="inline">{tok}<input type="hidden" name="version" value="{esc(version)}">'
            '<label class="mut"><input type="checkbox" name="confirm" value="yes" required> 되돌림 커밋을 만들고 태그를 canceled/ 로 옮기는 것을 확인합니다</label> '
            f'<button type="submit" class="sec">{esc(version)} 릴리즈 취소</button></form>')


def _releases_table(releases: list[dict], control: bool = False, token: str = "") -> str:
    if not releases:
        return '<p class="mut">릴리즈가 없습니다.</p>'
    rows = "".join(
        f'<tr class="{"canceled" if r.get("state") == "canceled" else ""}"><td>{esc(r.get("project") or "–")}</td><td>{esc(r["version"])}</td><td><a href="/runs/{esc(r["runId"])}">{esc(r["runId"])}</a></td>'
        f'<td>{esc(_RELEASE_STATES.get(r.get("state", ""), ""))}'
        + (_release_cancel_form(token, str(r["version"])) if control and r.get("state") == "latest" else "") + "</td>"
        f'<td class="path">{esc(str(r.get("commit") or "")[:8])}</td><td class="path">{esc(r.get("archive"))}</td></tr>' for r in releases
    )
    return f"<table><tr><th>결과물</th><th>버전</th><th>실행</th><th>상태</th><th>커밋</th><th>아카이브</th></tr>{rows}</table>"


def _cancel_form(token: str, run_id: str, label: str = "취소") -> str:
    return (f'<form method="post" action="/ui/runs/{esc(run_id)}/cancel" style="display:inline"><input type="hidden" name="token" value="{esc(token)}">'
            f'<button type="submit" class="sec">{esc(label)}</button></form>')


def _queue_section(queue: list[dict], control: bool, token: str) -> str:
    if not queue:
        return ""
    kinds = {"start": "새 요청", "gate": "게이트 응답", "resume": "이어하기"}
    rows = "".join(
        f'<tr><td class="num">{esc(q["position"])}</td><td>{esc(kinds.get(q["kind"], q["kind"]))}</td>'
        f'<td><a href="/runs/{esc(q["runId"])}">{esc(q["runId"])}</a><div class="path">{esc((q.get("request") or "")[:60])}</div></td>'
        f'<td class="path">{esc(q.get("queuedAt"))}</td><td>{_cancel_form(token, q["runId"]) if control else ""}</td></tr>' for q in queue
    )
    return f'<h2>대기열 ({len(queue)})</h2><table><tr><th class="num">순서</th><th>종류</th><th>실행</th><th>대기 시작</th><th></th></tr>{rows}</table>'


_PREVIEW_STATES = {"cli": "명령줄 도구", "running": "실행 중", "starting": "시작 중", "stopped": "중지됨", "failed": "실패", "external": "다른 프로그램이 사용 중", "unsupported": "실행할 결과물 없음"}


def _cli_form(token: str, script: str, args: str = "--help", stdin: str = "") -> str:
    tok = f'<input type="hidden" name="token" value="{esc(token)}">'
    return (f'<form method="post" action="/ui/preview/run" class="feedback">{tok}'
            f'<label class="mut">인자 <code>python {esc(script)}</code> 뒤에 붙일 것(셸을 거치지 않습니다)</label>'
            f'<input type="text" name="args" value="{esc(args)}" maxlength="2000" style="width:100%">'
            f'<label class="mut">표준입력(선택)</label><textarea name="stdin" rows="3" maxlength="20000">{esc(stdin)}</textarea>'
            '<button type="submit">실행해 보기</button></form>')


def cli_result_page(result: dict, args: str, stdin: str, *, token: str, status: dict) -> str:
    """CLI 결과물 한 번 실행의 결과 화면(D63). 출력은 에이전트가 만든 코드의 출력이므로 이스케이프한다."""
    code = "시간 초과로 끝냈습니다" if result.get("timedOut") else f'종료 코드 {esc(result.get("exitCode"))}'
    cls = "completed" if result.get("exitCode") == 0 else "failed"
    body = (
        _header(True) + "<main><h2>명령줄 도구 실행 결과</h2>"
        f'<div class="panel"><code>{esc(result.get("command"))}</code> <span class="badge {cls}">{code}</span>'
        f'<h3>표준 출력</h3><pre class="code">{esc(result.get("stdout")) or "(비어 있음)"}</pre>'
        f'<h3>표준 오류</h3><pre class="code">{esc(result.get("stderr")) or "(비어 있음)"}</pre>'
        + ('<p class="warn">출력이 길어 일부만 보입니다.</p>' if result.get("truncated") else "")
        + f'<p class="mut">작업 폴더에서 {esc(result.get("timeoutSec"))}초 제한으로 한 번 실행했습니다.</p></div>'
        + _cli_form(token, str(status.get("script", "")), args, stdin) + '<p><a href="/">← 대시보드</a></p></main>'
    )
    return page("명령줄 도구 실행", body)


def _preview_section(preview: dict | None, control: bool, token: str) -> str:
    """결과물 미리보기(D44). 열려 있으면 새 창으로 여는 바로가기를 보인다."""
    if preview is None:
        return ""
    state = preview.get("state", "")
    if state == "cli":  # 서버가 아니라 명령줄 도구: 인자를 넣어 한 번 실행해 본다(D63)
        form = _cli_form(token, str(preview.get("script", ""))) if control else '<p class="mut">읽기 전용 모드입니다. 실행해 보려면 <code>sglab serve --control</code> 로 시작하세요.</p>'
        return (f'<h2>결과물 미리보기</h2><div class="panel"><span class="badge cli">명령줄 도구</span> <code>{esc(preview.get("script"))}</code>'
                f'<p class="mut">{esc(preview.get("message"))}</p>{form}</div>')
    port = esc(preview.get("port"))
    opened = state in ("running", "external")
    link = (f'<a class="btn" href="{esc(preview.get("url"))}" target="_blank" rel="noopener noreferrer">결과물 열기 (새 창, 포트 {port}) ↗</a>' if opened
            else f'<span class="mut">포트 {port} 에서 열려 있지 않습니다.</span>')
    buttons = ""
    if control:
        tok = f'<input type="hidden" name="token" value="{esc(token)}">'
        if preview.get("canStart"):
            buttons = f'<form method="post" action="/ui/preview/start" style="display:inline">{tok}<button type="submit">결과물 서버 시작</button></form>'
        elif state in ("running", "starting"):
            buttons = f'<form method="post" action="/ui/preview/stop" style="display:inline">{tok}<button type="submit" class="sec">결과물 서버 끝내기</button></form>'
    note = f'<p class="warn">{esc(preview["message"])}</p>' if preview.get("message") else ""
    return (f'<h2>결과물 미리보기</h2><div class="panel"><span class="badge {esc(state)}">{esc(_PREVIEW_STATES.get(state, state))}</span> {link} {buttons}{note}'
            '<p class="mut">작업 폴더의 결과물을 이 PC 의 127.0.0.1 에서만 띄웁니다. 코드가 바뀌었으면 끝내고 다시 시작하세요.</p></div>')


def dashboard(runs: list[dict], gates: list[dict], releases: list[dict], *, control: bool, token: str, workdir: str = "", msg: str | None = None,
              queue: list[dict] | None = None, preview: dict | None = None, model_unset: bool = False,
              projects: dict | None = None) -> str:
    busy = any(r.get("running") for r in runs) or bool(queue) or (preview or {}).get("state") == "starting"
    body = (
        _header(control) + "<main>" + _flash(msg) + _alerts_banner(runs) + _stats(runs, releases) + _metrics_section(runs)
        + (_project_panel(projects, control, token) + _new_request_form(token, workdir, model_unset, projects) if control else '<p class="mut">읽기 전용입니다. 웹에서 실행하려면 <code>sglab serve --control</code> 로 시작하세요.</p>')
        + _preview_section(preview, control, token) + _gates_section(gates, control, token) + _queue_section(queue or [], control, token) + "<h2>실행</h2>" + _runs_table(runs) + "<h2>릴리즈</h2>" + _releases_table(releases, control, token) + "</main>"
    )
    return page("sglab 대시보드", body, refresh=4 if busy else None)


def _steps_cards(steps: list[dict]) -> str:
    """단계마다 카드. 요약은 마크다운으로 그리고(D47) 마지막 단계는 펼쳐 둔다."""
    if not steps:
        return '<p class="mut">기록된 단계가 없습니다.</p>'
    cards = []
    for i, s in enumerate(steps, 1):
        run = s.get("run") or {}
        tool = f' <span class="mut">[{esc(run.get("tool"))}]</span>' if run.get("tool") else ""
        nxt = f' → <b>{esc(s["chosen"])}</b>' if s.get("chosen") else ""
        cost = f' · {money(run.get("costUsd"))}' if run else ""
        gates = "".join(f'<p class="gatenote">게이트 <b>{esc(k)}</b>: {esc(v)}</p>' for k, v in (s.get("gates") or {}).items())
        body = f'<div class="md">{render_md(run.get("summary"))}</div>' if run.get("summary") else '<p class="mut">요약이 없습니다.</p>'
        opened = " open" if i == len(steps) else ""
        cards.append(
            f'<details class="stepcard"{opened}><summary><span class="num">{i}</span> <b>{esc(s.get("stage"))}</b>{tool}'
            f' <span class="mut">{esc(s.get("worker"))}</span>{nxt}<span class="mut">{cost}</span></summary>{gates}{body}</details>'
        )
    return "".join(cards)


_BASIS_LABEL = {
    "list": "정가 환산 추정(실제 청구액 아님)", "actual": "실제 청구액", "free": "무료", "mixed": "여러 종류 혼합", "unknown": "알 수 없음",
}


def basis_label(basis: object) -> str:
    return _BASIS_LABEL.get(str(basis), str(basis or "알 수 없음"))


def tok(value: object) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "-"


def _usage_panel(usage: dict | None, basis: object, total_cost: object) -> str:
    """실행 전체의 토큰 합계. 금액의 성격을 같이 적어 정가 환산 추정과 실비를 헷갈리지 않게 한다(D49)."""
    if not usage:
        return ""
    cells = [("입력", "inputTokens"), ("출력", "outputTokens"), ("캐시 읽기", "cacheReadTokens"), ("캐시 쓰기", "cacheCreationTokens"), ("사고", "thinkingTokens")]
    row = "".join(f"<td class=\"num\">{tok(usage.get(k))}</td>" for _, k in cells)
    head = "".join(f"<th class=\"num\">{esc(n)}</th>" for n, _ in cells)
    return (f'<h2>토큰 사용량</h2><table><tr>{head}</tr><tr>{row}</tr></table>'
            f'<p class="mut">금액 {money(total_cost)} — {esc(basis_label(basis))}. 사고 토큰은 출력에 포함되어 있습니다.</p>')


def _calls_section(run_id: str, calls: list[dict]) -> str:
    """호출 기록 목록. 각 줄에서 에이전트 활동(도구 호출·결과)과 프롬프트를 볼 수 있다(D50)."""
    if not calls:
        return ""
    rows = []
    for c in calls:
        label = f'<a href="/runs/{esc(run_id)}/calls/{esc(c["file"])}">{esc(c["stage"])} · {esc(c["kind"])}</a>'
        note = f' <span class="badge failed">{esc(c["error"])[:60]}</span>' if c.get("error") else ""
        rows.append(f'<tr><td>{label}{note}</td><td class="num">{tok(c["inputTokens"])}</td><td class="num">{tok(c["outputTokens"])}</td>'
                    f'<td class="num">{esc(c["toolCalls"])}</td><td class="num">{_dur(c["durationMs"] / 1000)}</td><td class="num">{money(c["costUsd"])}</td></tr>')
    return ('<h2>호출 기록</h2><table><tr><th>호출</th><th class="num">입력 토큰</th><th class="num">출력 토큰</th>'
            '<th class="num">도구 호출</th><th class="num">시간</th><th class="num">금액</th></tr>' + "".join(rows) + "</table>")


_TRACE_LABEL = {"thinking": "사고", "text": "발화", "tool": "도구 호출", "result": "도구 결과", "note": "알림"}


def call_page(run_id: str, file: str, data: dict, *, control: bool) -> str:
    """호출 하나의 상세: 사용량·모델별 금액, 에이전트 활동, 프롬프트."""
    name = file.removesuffix(".json")
    parts = [_header(control), f'<main><p><a href="/runs/{esc(run_id)}">← {esc(run_id)}</a></p><h2 style="margin-top:0">{esc(name)}</h2>']
    if data.get("error"):
        parts.append(f'<div class="panel"><span class="badge failed">{esc(data.get("status") or "error")}</span> {esc(data["error"])}</div>')
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    models = data.get("models") if isinstance(data.get("models"), list) else []
    parts.append(f'<p class="mut">금액 {money(data.get("costUsd"))} — {esc(basis_label(data.get("costBasis")))}'
                 + (f' (claude 가 보고한 정가 환산 추정 {money(data["listCostUsd"])}, 청구되지 않음)' if data.get("listCostUsd") else "")
                 + f' · 백엔드 {esc(data.get("backend") or "claude")}' + (f' · 프로필 {esc(data["profile"])}' if data.get("profile") else "") + f' · 턴 {esc(data.get("turns"))} · '
                 f'{_dur(float(data.get("durationMs") or 0) / 1000)} · 종료 사유 {esc(data.get("stopReason") or "-")}</p>')
    if models:
        mrows = "".join(
            f'<tr><td>{esc(m.get("model"))}<br><span class="mut">{esc(m.get("provider"))}</span></td><td class="num">{tok(m.get("inputTokens"))}</td>'
            f'<td class="num">{tok(m.get("outputTokens"))}</td><td class="num">{tok(m.get("cacheReadTokens"))}</td><td class="num">{tok(m.get("cacheCreationTokens"))}</td>'
            f'<td class="num">{tok(m.get("thinkingTokens"))}</td><td class="num">{money(m.get("costUsd"))}<br><span class="mut">{esc(basis_label(m.get("costBasis")))}</span></td></tr>'
            for m in models)
        parts.append('<h2>모델별 사용량</h2><table><tr><th>모델</th><th class="num">입력</th><th class="num">출력</th><th class="num">캐시 읽기</th>'
                     '<th class="num">캐시 쓰기</th><th class="num">사고</th><th class="num">금액</th></tr>' + mrows + "</table>")
    elif usage:
        parts.append(_usage_panel(usage, data.get("costBasis"), data.get("costUsd")))
    if data.get("denials"):
        parts.append('<h2>거부된 도구 호출</h2><ul>' + "".join(f"<li><code>{esc(x)}</code></li>" for x in data["denials"]) + "</ul>")
    trace = data.get("trace") if isinstance(data.get("trace"), list) else []
    if trace:
        items = []
        for t in trace:
            kind = str(t.get("kind"))
            title = esc(_TRACE_LABEL.get(kind, kind))
            if kind == "tool":
                head, body = f'{title} <b>{esc(t.get("name"))}</b>', f'<pre>{esc(t.get("input"))}</pre>'
            elif kind == "result":
                head, body = title + (' <span class="badge failed">오류</span>' if t.get("error") else ""), f'<pre>{esc(t.get("text"))}</pre>'
            else:
                head, body = title, f'<pre>{esc(t.get("text"))}</pre>'
            items.append(f'<details class="act {esc(kind)}"{" open" if kind in ("tool", "text") else ""}><summary>{head}</summary>{body}</details>')
        parts += ["<h2>에이전트 활동</h2>", "".join(items)]
    else:
        parts.append('<p class="mut">이 호출에는 활동 기록이 없습니다(이전 버전 기록이거나 도구 단계).</p>')
    if data.get("structured") is not None:
        parts.append(f'<details class="act"><summary>구조화된 응답</summary><pre>{esc(json.dumps(data["structured"], ensure_ascii=False, indent=2))}</pre></details>')
    for label, key in (("프롬프트", "prompt"), ("시스템 프롬프트", "systemPrompt")):
        if data.get(key):
            parts.append(f'<details class="act"><summary>{label}</summary><pre>{esc(data[key])}</pre></details>')
    parts.append("</main>")
    return page(f"{name} · sglab", "".join(parts))


def settings_page(view: dict, agents: list[dict], *, control: bool, token: str, msg: str | None = None, test: dict | None = None,
                  edit: dict | None = None) -> str:
    """환경설정 화면(D52): 활성 프로필, 프로필 표, 연결 시험 결과, 추가·수정 폼, 설치된 코딩 에이전트.
    키 값은 어디에도 나오지 않는다. 키 환경 변수의 **이름**과 "설정됨/없음"만 보인다."""
    tok_input = f'<input type="hidden" name="token" value="{esc(token)}">'
    rows = []
    for p in view["profiles"]:
        key = (f'{esc(p["apiKeyEnv"])} <span class="badge {"completed" if p["keyEnvSet"] else "failed"}">{"설정됨" if p["keyEnvSet"] else "없음"}</span>'
               if p["apiKeyEnv"] else '<span class="mut">-</span>')
        dest = esc(p["baseUrl"]) if p["baseUrl"] else '<span class="mut">CLI 기본(로그인한 계정)</span>'
        name = f'<b>{esc(p["name"])}</b>' + (' <span class="badge running">사용 중</span>' if p["active"] else "")
        actions = ""
        if control:
            def btn(path: str, label: str, cls: str = "sec") -> str:
                return (f'<form method="post" action="/ui/settings/{path}" style="display:inline">{tok_input}'
                        f'<input type="hidden" name="name" value="{esc(p["name"])}"><button type="submit" class="{cls}">{label}</button></form> ')
            actions = ((btn("use", "사용") if not p["active"] else "") + btn("test", "연결 시험")
                       + f'<a href="/settings?edit={esc(p["name"])}#form">수정</a> '
                       + (btn("delete", "삭제") if p["name"] != "default" else ""))
        rows.append(f'<tr><td>{name}</td><td>{esc(p["backend"])}</td><td>{esc(p["model"] or "기본")}</td><td>{dest}</td><td>{key}</td>'
                    f'<td>{"무료(정가 환산은 참고만)" if p["costMode"] == "free" else "claude 보고 금액"}</td><td>{actions}</td></tr>')
    parts = [_header(control), "<main>", _flash(msg), '<h2 style="margin-top:0">환경설정 · 에이전트 프로필</h2>',
             '<p class="mut">stage 를 실제로 수행할 코딩 에이전트를 고릅니다. <b>키 값은 저장하지 않습니다</b> — 키를 담은 환경 변수의 <b>이름</b>만 적습니다. '
             "서버를 연 뒤에 환경 변수를 만들었다면 서버를 다시 시작해야 보입니다.</p>",
             '<table><tr><th>이름</th><th>백엔드</th><th>모델</th><th>주소</th><th>키 환경 변수</th><th>금액 처리</th><th></th></tr>' + "".join(rows) + "</table>"]
    if test:
        res = test["result"]
        body = f'<p><b>{esc(test["name"])}</b>: <span class="badge {"completed" if res["ok"] else "failed"}">{"성공" if res["ok"] else "실패"}</span> {esc(res["message"])}</p>'
        if res.get("models"):
            m = res["models"]
            body += f'<p class="mut">모델 예: {esc(", ".join(m["sample"]))}</p>'
        if res.get("usage"):
            u = res["usage"]
            plats = "".join(f'<tr><td>{esc(x["platform"])}</td><td class="num">{tok(x["requests"])}</td><td class="num">{tok(x["tokens"])}</td></tr>' for x in u["byPlatform"])
            body += (f'<p>{esc(u["month"])} 누계: 요청 {tok(u["requests"])}건 · 토큰 {tok(u["tokens"])} <span class="mut">(초기화 {esc(u["resetsAt"])})</span><br>'
                     + (f'<b>잔여</b>: 토큰 {tok(u["remaining"]["tokens"])} · 요청 {tok(u["remaining"]["requests"])}' if u["remaining"] else '<b>잔여량: 알 수 없음</b>')
                     + f' <span class="mut">— {esc(u["note"])}</span></p>'
                     + (f'<table><tr><th>제공자</th><th class="num">요청</th><th class="num">토큰</th></tr>{plats}</table>' if plats else ""))
        parts.append(f'<h2>연결 시험 결과</h2><div class="panel">{body}</div>')
    if control:
        e = edit or {"name": "", "backend": "claude", "model": "", "baseUrl": "", "apiKeyEnv": "", "costMode": "reported"}
        opts = lambda items, cur: "".join(f'<option value="{esc(i)}"{" selected" if i == cur else ""}>{esc(i)}</option>' for i in items)  # noqa: E731
        parts.append(
            f'<h2 id="form">{"프로필 수정" if edit else "프로필 추가"}</h2><div class="panel"><form method="post" action="/ui/settings/save">{tok_input}'
            f'<p><label>이름 <input type="text" name="name" value="{esc(e["name"])}" maxlength="40" required placeholder="freellm"></label></p>'
            f'<p><label>백엔드 <select name="backend">{opts(view["backends"], e["backend"])}</select></label> '
            f'<label>비용 처리 <select name="costMode">{opts(["reported", "free"], e["costMode"])}</select></label>'
            '<span class="mut"> free 는 무료 모델용: 금액을 0 으로 기록합니다.</span></p>'
            f'<p><label>모델 <input type="text" name="model" value="{esc(e["model"] or "")}" maxlength="100" placeholder="비우면 CLI 기본"></label></p>'
            f'<p><label>호환 서버 주소 <input type="text" name="baseUrl" value="{esc(e["baseUrl"] or "")}" maxlength="300" placeholder="http://127.0.0.1:31415/v1 (비우면 로그인한 계정)"></label></p>'
            f'<p><label>키 환경 변수 이름 <input type="text" name="apiKeyEnv" value="{esc(e["apiKeyEnv"] or "")}" maxlength="64" placeholder="FREELLMAPI_KEY"></label>'
            '<span class="mut"> 키 값이 아니라 <b>이름</b>입니다.</span></p>'
            '<p class="warn">주소를 적으면 프롬프트와 작업 폴더의 내용이 그 서버로 전송됩니다.</p>'
            '<button type="submit">저장</button></form></div>')
    else:
        parts.append('<p class="mut">읽기 전용입니다. 수정하려면 <code>sglab serve --control</code> 로 시작하거나 <code>sglab settings</code> 명령을 쓰세요.</p>')
    arows = "".join(
        f'<tr><td>{esc(a["name"])}</td><td>{("설치됨 " + esc(a["version"] or "")) if a["installed"] else "<span class=mut>없음</span>"}</td>'
        f'<td>{"sglab 이 실행할 수 있음" if a["supported"] else "<span class=mut>아직 지원하지 않음</span>"}</td></tr>' for a in agents)
    parts += ["<h2>이 PC 의 코딩 에이전트</h2>", f"<table><tr><th>이름</th><th>상태</th><th>sglab</th></tr>{arows}</table>",
              '<p class="mut">백엔드는 <b>Claude Code</b> 와 <b>opencode</b> 중 하나를 골라 씁니다. 다른 코딩 에이전트는 감지하지 않으며 아직 지원하지 않습니다. '
              "나중에 <code>backends.py</code> 의 백엔드 표에 호출 함수를 추가하면 이 화면의 백엔드 선택과 감지에 나타나도록 확장할 수 있습니다.</p>", "</main>"]
    return page("설정 · sglab", "".join(parts))


def _dur(sec: object) -> str:
    try:
        n = int(float(sec))
    except (TypeError, ValueError):
        return ""
    return f"{n // 60}분 {n % 60}초" if n >= 60 else f"{n}초"


_ACTION_LABEL = {"gate": "지금 필요한 조치", "failed": "지금 필요한 조치", "stopped": "지금 필요한 조치", "running": "진행 중", "done": "완료"}


def _flow_panel(flow: dict | None) -> str:
    """실행 화면 맨 위: 지금 상태·필요한 조치 한 줄과 전체 stage 흐름(D46)."""
    if not flow:
        return ""
    act = flow["action"]
    extra = []
    if flow.get("elapsedSec") is not None:
        extra.append(f"실행 {_dur(flow['elapsedSec'])}")
    if flow.get("stageElapsedSec") is not None:
        extra.append(f"현재 단계 {_dur(flow['stageElapsedSec'])}")
    extra.append(f"누적 비용 {money(flow.get('totalCost'))}")
    banner = (f'<div class="action {esc(act["kind"])}"><span class="lbl">{esc(_ACTION_LABEL.get(act["kind"], "상태"))}</span>'
              f'<span>{esc(act["text"])}</span>' + ('<a href="#gate">응답하러 가기 ↓</a>' if act["kind"] == "gate" else "")
              + f'<span class="meta">{esc(" · ".join(extra))}</span></div>')
    steps = []
    for s in flow["stages"]:
        detail = " · ".join(x for x in (
            f"{s['visits']}회" if s["visits"] > 1 else "", _dur(s["seconds"]) if s["seconds"] else "", money(s["cost"]) if s["cost"] else "") if x)
        label = {"current": "지금", "skipped": "건너뜀", "todo": "대기"}.get(s["state"], "")
        steps.append(f'<li class="step {esc(s["state"])}"><b>{esc(s["name"])}</b><span>{esc(label or detail or "완료")}'
                     + (f" · {esc(detail)}" if label == "지금" and detail else "") + "</span></li>")
    return banner + '<ol class="flow">' + "".join(steps) + "</ol>"


def _changes_panel(run_id: str, summary: dict | None) -> str:
    """변경 요약 한 줄과 상세 링크(P7). 게이트에서 사람이 "에이전트 말" 대신 실제 변경을 볼 수 있게 한다."""
    if not summary:
        return ""
    where = "결과 커밋 기준" if summary.get("mode") == "commit" else "아직 커밋 전(승인하면 이 내용이 릴리즈된다)"
    return (f'<div class="panel"><b>변경 내용</b> — {esc(summary["fileCount"])}개 파일 · <span style="color:#1a7f37">+{esc(summary["added"])}</span> '
            f'<span style="color:#b42318">−{esc(summary["deleted"])}</span> <span class="mut">({esc(where)})</span> '
            f'<a href="/runs/{esc(run_id)}/changes">변경 보기 →</a></div>')


def _diff_html(diff: str) -> str:
    out = []
    for ln in diff.splitlines():
        cls = "hunk" if ln.startswith("@@") else "add" if ln.startswith("+") else "del" if ln.startswith("-") else ""
        out.append(f'<span class="{cls}">{esc(ln)}</span>' if cls else esc(ln) + "\n")
    return "".join(out)


def changes_page(run_id: str, data: dict, *, control: bool) -> str:
    """실행이 만든 변경의 파일 목록과 diff. 모든 값을 이스케이프한다."""
    names = {"added": "새 파일", "modified": "수정", "deleted": "삭제"}
    where = "결과 커밋 기준" if data.get("mode") == "commit" else "작업 폴더 기준(아직 커밋 전)"
    parts = [_header(control), f'<main><p><a href="/runs/{esc(run_id)}">← {esc(run_id)}</a></p><h2 style="margin-top:0">변경 내용</h2>',
             f'<p class="mut">{esc(data["fileCount"])}개 파일 · +{esc(data["added"])} −{esc(data["deleted"])} · {esc(where)}</p>']
    if data.get("truncated"):
        parts.append('<p class="warn">크기 상한 때문에 일부 파일이나 diff 가 잘렸습니다. 전체는 결과물 폴더에서 <code>git diff</code> 로 보세요.</p>')
    if not data["files"]:
        parts.append('<p class="mut">변경된 파일이 없습니다.</p>')
    for f in data["files"]:
        head = f'<summary><b>{esc(f["path"])}</b> <span class="mut">{esc(names.get(f["status"], f["status"]))} · +{esc(f["added"])} −{esc(f["deleted"])}</span></summary>'
        if f.get("binary"):
            body = '<p class="mut">바이너리 파일이라 내용을 보이지 않습니다.</p>'
        else:
            body = f'<pre class="diff">{_diff_html(f.get("diff") or "")}</pre>' + ('<p class="mut">… 이 파일은 잘렸습니다.</p>' if f.get("truncated") else "")
        parts.append(f'<details class="panel" open>{head}{body}</details>')
    parts.append("</main>")
    return page("변경 내용 · " + run_id, "".join(parts))


def run_page(detail: dict, *, control: bool, token: str, msg: str | None = None) -> str:
    r, meta = detail["run"], detail.get("meta") or {}
    running = bool(detail.get("running"))
    status = r["status"]
    parts = [_header(control), "<main>", _flash(msg),
             f'<p><a href="/">← 목록</a></p><h2 style="margin-top:0">{esc(r["id"])} {badge(status, running)}</h2>',
             _flow_panel(detail.get("flow"))]
    gate = detail.get("pendingGate")
    if control and running:
        parts.append('<div class="panel">' + _cancel_form(token, r["id"], "실행 중단")
                     + ' <span class="mut">진행 중인 에이전트 호출을 끝내고 지금까지의 기록은 남깁니다(이어하기 가능).</span></div>')
    if status == "gate-pending" and gate and not running:
        review = next((x for x in reversed(detail.get("steps") or []) if x.get("stage") == gate.get("stage") and (x.get("run") or {}).get("summary")), None)
        if review:
            parts.append(f'<h2>검토할 내용 <span class="mut">({esc(gate.get("stage"))} 결과)</span></h2><div class="panel md">{render_md(review["run"]["summary"])}</div>')
        parts.append(_changes_panel(r["id"], detail.get("changeSummary")))
        parts.append('<h2 id="gate">응답을 기다리는 게이트</h2>' + (_gate_form(token, r["id"], gate, detail.get("plan")) if control
                                                      else f'<div class="panel">{_decisions_block(gate)}{esc(gate.get("gate"))}: {esc(gate.get("prompt"))}<p class="mut">읽기 전용 모드입니다.</p></div>'))
    elif control and not running and status not in ("completed", "gate-pending"):
        parts.append(f'<form method="post" action="/ui/runs/{esc(r["id"])}/resume"><input type="hidden" name="token" value="{esc(token)}">'
                     '<button type="submit" class="sec">이어하기(기록된 결과는 다시 실행하지 않는다)</button></form>')
    parts.append(f'<div class="panel"><b>요청</b><p>{esc(r["request"])}</p>'
                 f'<p class="mut">비용 {money(r["cost"])} · 호출 {esc(r["calls"])} · 되돌림 {esc(r["loops"])} · 모델 {esc(_models_text(r))} · 시작 {esc(r.get("startedAt"))}'
                 f'<br>작업 폴더 {esc(meta.get("workdir"))}</p></div>')
    if status != "gate-pending":
        parts.append(_changes_panel(r["id"], detail.get("changeSummary")))
    if r.get("path"):
        parts.append(f'<p class="path">경로: {esc(" → ".join(r["path"]))}</p>')
    if r.get("tag") or r.get("release"):
        arch = next((s["run"]["data"].get("archive") for s in detail.get("steps", []) if (s.get("run") or {}).get("data", {}) and isinstance(s["run"]["data"], dict) and s["run"]["data"].get("archive")), None)
        parts.append(f'<div class="panel"><b>산출물</b><p>태그 {esc(r.get("tag"))} · 커밋 {esc(str(r.get("commit") or "")[:8])}'
                     + (f' · 릴리즈 <b>{esc(r["release"])}</b>' if r.get("release") else "") + (f'<br><span class="path">{esc(arch)}</span>' if arch else "") + "</p></div>")
    parts += ["<h2>단계</h2>", _steps_cards(detail.get("steps") or [])]
    parts.append(_usage_panel(detail.get("usage"), detail.get("costBasis"), r.get("cost")))
    parts.append(_calls_section(r["id"], detail.get("calls") or []))
    if detail.get("progress"):
        parts += ["<h2>진행 출력</h2>", f'<pre>{esc(chr(10).join(detail["progress"]))}</pre>']
    parts.append("</main>")
    return page(f"{r['id']} · sglab", "".join(parts), refresh=3 if running else None)


def startup_failure_page(run_id: str, progress: list[str], *, control: bool, queue_position: int | None = None, token: str = "") -> str:
    wait = (f'<p>대기열 <b>{esc(queue_position)}번째</b>입니다. 앞의 실행이 끝나면 시작합니다.</p>' + (_cancel_form(token, run_id) if control else "")
            if queue_position else "<p>기록이 만들어지기 전에 끝났거나 시작 중입니다.</p>")
    body = (_header(control) + f'<main><p><a href="/">← 목록</a></p><h2>{esc(run_id)} {badge("incomplete")}</h2>' + wait + (f"<pre>{esc(chr(10).join(progress))}</pre>" if progress else "") + "</main>")
    return page(f"{run_id} · sglab", body, refresh=3)


def not_found_page(control: bool) -> str:
    return page("없음 · sglab", _header(control) + '<main><h2>없는 페이지입니다</h2><p><a href="/">← 목록</a></p></main>')
