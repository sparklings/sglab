"""SPEC §3 파일 형식 파서 테스트."""

from __future__ import annotations

import pytest

from sglab.diagnostics import OfsParseError
from sglab.parse import normalize_newlines, parse_markdown, parse_yaml_mapping


class TestNormalizeNewlines:
    def test_crlf_and_cr_become_lf(self):
        assert normalize_newlines("a\r\nb\rc\n") == "a\nb\nc\n"

    def test_bom_is_removed(self):
        assert normalize_newlines("\ufeffabc") == "abc"


class TestYamlMapping:
    def test_simple_mapping(self):
        assert parse_yaml_mapping("a: 1\nb: [x, y]\n") == {"a": 1, "b": ["x", "y"]}

    def test_duplicate_keys_are_rejected(self):
        # SPEC §3: "Duplicate mapping keys MUST be rejected."
        # PyYAML 은 조용히 덮어쓰지만 우리는 거부해야 한다.
        with pytest.raises(OfsParseError) as exc:
            parse_yaml_mapping("name: a\nname: b\n")
        assert exc.value.code == "parse.duplicate-key"
        assert exc.value.line == 2

    def test_nested_duplicate_keys_are_rejected(self):
        with pytest.raises(OfsParseError) as exc:
            parse_yaml_mapping("outer:\n  k: 1\n  k: 2\n")
        assert exc.value.code == "parse.duplicate-key"

    def test_top_level_list_is_rejected(self):
        with pytest.raises(OfsParseError) as exc:
            parse_yaml_mapping("- a\n- b\n")
        assert exc.value.code == "parse.not-a-mapping"

    def test_empty_document_is_rejected(self):
        with pytest.raises(OfsParseError) as exc:
            parse_yaml_mapping("")
        assert exc.value.code == "parse.not-a-mapping"

    def test_multiple_documents_are_rejected(self):
        with pytest.raises(OfsParseError) as exc:
            parse_yaml_mapping("a: 1\n---\nb: 2\n")
        assert exc.value.code == "parse.yaml-syntax"

    def test_syntax_error_reports_line(self):
        with pytest.raises(OfsParseError) as exc:
            parse_yaml_mapping("a: [1, 2\nb: 3\n")
        assert exc.value.code == "parse.yaml-syntax"
        assert exc.value.line is not None

    def test_non_string_keys_are_rejected(self):
        # JSON 데이터 모델로 옮길 수 없다(스키마는 JSON 기준).
        with pytest.raises(OfsParseError) as exc:
            parse_yaml_mapping("1: a\n")
        assert exc.value.code == "parse.non-string-key"

    def test_yaml_1_2_booleans(self):
        # YAML 1.2 에서 yes/no 는 문자열이다. SPEC 은 YAML 버전을 명시하지 않는다(docs/decisions.md D1 참고).
        assert parse_yaml_mapping("a: yes\nb: true\n") == {"a": "yes", "b": True}

    def test_dates_become_strings(self):
        assert parse_yaml_mapping("d: 2026-12-24\n") == {"d": "2026-12-24"}


class TestMarkdown:
    def test_frontmatter_and_body(self):
        doc = parse_markdown("---\ndescription: hi\n---\nBody text\nline 2\n")
        assert doc.frontmatter == {"description": "hi"}
        assert doc.body == "Body text\nline 2\n"

    def test_empty_frontmatter_is_empty_mapping(self):
        doc = parse_markdown("---\n---\nbody")
        assert doc.frontmatter == {}
        assert doc.body == "body"

    def test_frontmatter_with_only_comments_is_empty_mapping(self):
        doc = parse_markdown("---\n# nothing\n---\nbody")
        assert doc.frontmatter == {}

    def test_crlf_input(self):
        doc = parse_markdown("---\r\na: 1\r\n---\r\nbody\r\n")
        assert doc.frontmatter == {"a": 1}
        assert doc.body == "body\n"

    def test_body_is_raw_text(self):
        # 본문은 Markdown AST 로 파싱하지 않는다. 안의 --- 도 그대로 보존한다.
        doc = parse_markdown("---\na: 1\n---\n# Title\n\n---\n\ntext\n")
        assert doc.body == "# Title\n\n---\n\ntext\n"

    def test_missing_opening_fence(self):
        with pytest.raises(OfsParseError) as exc:
            parse_markdown("a: 1\n---\nbody")
        assert exc.value.code == "parse.frontmatter-open"

    def test_missing_closing_fence(self):
        with pytest.raises(OfsParseError) as exc:
            parse_markdown("---\na: 1\nbody")
        assert exc.value.code == "parse.frontmatter-close"

    def test_frontmatter_must_be_mapping(self):
        with pytest.raises(OfsParseError) as exc:
            parse_markdown("---\n- a\n- b\n---\nbody")
        assert exc.value.code == "parse.not-a-mapping"

    def test_duplicate_key_in_frontmatter_has_file_relative_line(self):
        # frontmatter 안 2번째 줄 중복 -> 파일 기준 3번째 줄(여는 펜스가 1줄)
        with pytest.raises(OfsParseError) as exc:
            parse_markdown("---\nname: a\nname: b\n---\nbody")
        assert exc.value.code == "parse.duplicate-key"
        assert exc.value.line == 3

    def test_empty_file(self):
        with pytest.raises(OfsParseError) as exc:
            parse_markdown("")
        assert exc.value.code == "parse.frontmatter-open"
