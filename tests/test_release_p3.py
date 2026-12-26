"""릴리즈 완성도(P3, D60): 버전 올림 규칙, 릴리즈 노트 구성, 릴리즈 취소."""

from __future__ import annotations

import pytest
from test_run import FULL, FakeAgent, FakeTools, make, run

from sglab.cli import main
from sglab.deliverable import ensure_repo, git, tags
from sglab.release import ReleaseError, cancel_release, make_release, next_version
from sglab.verify import previous_release


def ws_with(tmp_path, name="ws"):
    ws = tmp_path / name
    ensure_repo(ws)
    (ws / "app.py").write_text("print(1)\n", encoding="utf-8")
    return ws


class TestVersionBump:
    def test_minor_is_the_default_and_patch_adds_a_third_number(self):
        assert next_version([]) == "v0.1"
        assert next_version(["v0.1", "v0.2"]) == "v0.3"
        assert next_version(["v0.1", "v0.2"], "patch") == "v0.2.1"
        assert next_version(["v0.2", "v0.2.1"], "patch") == "v0.2.2"
        assert next_version(["v0.2", "v0.2.3"], "minor") == "v0.3"

    def test_first_release_is_always_v0_1(self):
        assert next_version([], "patch") == "v0.1"

    def test_numeric_not_lexical_order(self):
        assert next_version(["v0.9", "v0.10", "v0.10.2"], "patch") == "v0.10.3"

    def test_unknown_bump_is_rejected(self):
        with pytest.raises(ValueError):
            next_version(["v0.1"], "major")

    def test_make_release_uses_the_bump(self, tmp_path):
        ws = ws_with(tmp_path)
        make_release(ws, "r1", "첫 요청", "내용", tmp_path / "log")
        (ws / "app.py").write_text("print(2)\n", encoding="utf-8")
        rel = make_release(ws, "r2", "버그 수정", "내용", tmp_path / "log", bump="patch")
        assert rel["version"] == "v0.1.1" and rel["bump"] == "patch"
        assert "v0.1.1" in tags(ws)
        assert (tmp_path / "log" / "ws-v0.1.1.zip").is_file()

    def test_previous_release_sees_patch_tags(self, tmp_path):
        ws = ws_with(tmp_path)
        make_release(ws, "r1", "a", "n", tmp_path / "log")
        (ws / "app.py").write_text("print(2)\n", encoding="utf-8")
        make_release(ws, "r2", "b", "n", tmp_path / "log", bump="patch")
        assert previous_release(ws) == "v0.1.1"


class TestBumpChoice:
    def run_with(self, tmp_path, approval, answer):
        tools = FakeTools()
        script = {**FULL, "work:release_approval": approval}
        trace = run(make(tmp_path, FakeAgent(script), tools=tools, gate_answers={"release_signoff": [answer]}))
        assert trace.status == "completed"
        return tools.releases[0]

    def test_agent_proposal_is_used(self, tmp_path):
        assert self.run_with(tmp_path, {"summary": "문구 수정", "openGates": [], "bump": "patch"}, "approved")["bump"] == "patch"

    def test_missing_proposal_defaults_to_minor(self, tmp_path):
        assert self.run_with(tmp_path, {"summary": "x", "openGates": []}, "approved")["bump"] == "minor"

    def test_human_can_override_in_the_gate_answer(self, tmp_path):
        assert self.run_with(tmp_path, {"summary": "x", "openGates": [], "bump": "minor"}, "approved patch")["bump"] == "patch"
        assert self.run_with(tmp_path / "b", {"summary": "x", "openGates": [], "bump": "patch"}, "approved: minor")["bump"] == "minor"

    def test_the_gate_prompt_schema_asks_for_a_bump(self, tmp_path):
        agent = FakeAgent(FULL)
        run(make(tmp_path, agent))
        call = next(c for c in agent.calls if c["key"] == "work:release_approval")
        assert call["schema"]["properties"]["bump"]["enum"] == ["minor", "patch"] and "bump" in call["schema"]["required"]
        assert "patch" in call["prompt"]


class TestReleaseNotes:
    def test_notes_collect_spec_implementation_review_and_checks(self, tmp_path):
        tools = FakeTools()
        script = {**FULL, "work:triage": {"summary": "큼", "next": "spec"}, "work:spec": {"summary": "SPEC: 태그 필터"}, "decide:spec": {"next": "implement", "reason": "승인"},
                  "work:release_approval": {"summary": "태그 추가", "openGates": []}}
        run(make(tmp_path, FakeAgent(script), tools=tools, gate_answers={"schema_signoff": ["approved"]}))
        notes = tools.releases[0]["notes"]
        assert notes.startswith("태그 추가")
        assert "- 스펙: SPEC: 태그 필터" in notes and "- 구현: 구현 완료, pytest 통과" in notes
        assert "- 검토: 문제 없음" in notes and "- 점검: pytest 통과" in notes

    def test_regression_warnings_are_listed(self, tmp_path):
        from sglab.verify import Check, VerifyResult

        class Warn(FakeTools):
            def verify(self, wd, **kw):
                return VerifyResult(True, [Check("pytest", True, "3 passed"), Check("회귀 검사", False, "test_old 실패", blocking=False)])
        tools = Warn()
        run(make(tmp_path, FakeAgent(FULL), tools=tools))
        notes = tools.releases[0]["notes"]
        assert "- 경고: 회귀 검사 (test_old 실패)" in notes

    def test_no_empty_sections(self, tmp_path):
        tools = FakeTools()
        run(make(tmp_path, FakeAgent(FULL), tools=tools))
        notes = tools.releases[0]["notes"]
        assert "스펙" not in notes and "경고" not in notes  # triage → implement 경로에는 spec 이 없다


class TestNotesLength:
    LONG = "문장입니다. " * 200  # 1,200자 이상

    def notes(self, tmp_path, approval, **script):
        tools = FakeTools()
        run(make(tmp_path, FakeAgent({**FULL, "work:release_approval": approval, **script}), tools=tools))
        return tools.releases[0]["notes"]

    def test_head_is_clipped_at_a_word_boundary_with_an_ellipsis(self, tmp_path):
        notes = self.notes(tmp_path, {"summary": self.LONG, "openGates": []})
        head = notes.splitlines()[0]
        assert len(head) <= 601 and head.endswith("…") and not head[:-1].endswith(" ")

    def test_sections_are_shorter_than_the_head(self, tmp_path):
        notes = self.notes(tmp_path, {"summary": "짧은 노트", "openGates": []}, **{"work:implement": {"summary": self.LONG}})
        line = next(ln for ln in notes.splitlines() if ln.startswith("- 구현:"))
        assert len(line) <= len("- 구현: ") + 241 and line.endswith("…")

    def test_short_text_is_untouched(self, tmp_path):
        notes = self.notes(tmp_path, {"summary": "짧은 노트", "openGates": []})
        assert notes.splitlines()[0] == "짧은 노트" and "…" not in notes

    def test_prompt_asks_for_a_short_note(self, tmp_path):
        agent = FakeAgent(FULL)
        run(make(tmp_path, agent))
        call = next(c for c in agent.calls if c["key"] == "work:release_approval")
        assert "600자" in call["prompt"] or "600자" in call["system"]


class TestCancel:
    def released(self, tmp_path, n=2):
        ws = ws_with(tmp_path)
        for i in range(n):
            (ws / "app.py").write_text(f"print({i})\n", encoding="utf-8")
            make_release(ws, f"r{i}", f"요청{i}", f"내용{i}", tmp_path / "log")
        return ws

    def test_cancels_the_latest_release_and_keeps_history(self, tmp_path):
        ws = self.released(tmp_path)
        out = cancel_release(ws)
        assert out["version"] == "v0.2" and out["tag"] == "canceled/v0.2"
        assert "v0.2" not in tags(ws) and "canceled/v0.2" in tags(ws, "canceled/")
        text = (ws / "CHANGELOG.md").read_text(encoding="utf-8")
        assert "## v0.2" not in text and "## v0.1" in text  # 변경 이력에서 빠진다
        assert (ws / "app.py").read_text(encoding="utf-8") == "print(1)\n"  # 코드는 그대로
        assert git(ws, "log", "-1", "--format=%s").stdout.strip().startswith("Revert")  # 되감지 않고 되돌림 커밋을 남긴다

    def test_next_release_reuses_the_number(self, tmp_path):
        ws = self.released(tmp_path)
        cancel_release(ws)
        (ws / "app.py").write_text("print(9)\n", encoding="utf-8")
        assert make_release(ws, "r9", "다시", "n", tmp_path / "log")["version"] == "v0.2"

    def test_only_the_latest_release_can_be_canceled(self, tmp_path):
        ws = self.released(tmp_path)
        with pytest.raises(ReleaseError, match="최신"):
            cancel_release(ws, "v0.1")

    def test_requires_a_clean_tree_and_a_release(self, tmp_path):
        ws = self.released(tmp_path)
        (ws / "app.py").write_text("dirty\n", encoding="utf-8")
        with pytest.raises(ReleaseError, match="커밋하지 않은"):
            cancel_release(ws)
        empty = ws_with(tmp_path, "empty")
        with pytest.raises(ReleaseError, match="릴리즈가 없습니다"):
            cancel_release(empty)

    def test_cli_asks_before_canceling_and_yes_skips_it(self, tmp_path, monkeypatch, capsys):
        ws = self.released(tmp_path)
        monkeypatch.setattr("builtins.input", lambda *_: "n")
        assert main(["release-cancel", "--workdir", str(ws)]) == 1
        assert "v0.2" in tags(ws)
        assert main(["release-cancel", "--workdir", str(ws), "--yes"]) == 0
        assert "v0.2" not in tags(ws) and "canceled/v0.2" in capsys.readouterr().out

    def test_cli_reports_errors(self, tmp_path, capsys):
        assert main(["release-cancel", "--workdir", str(ws_with(tmp_path)), "--yes"]) == 1
        assert "릴리즈가 없습니다" in capsys.readouterr().err
