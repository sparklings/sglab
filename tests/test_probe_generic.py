"""결과물 점검 도구(probe_deliverable)가 특정 앱을 가정하지 않는지 시험한다. flask 없이 순수 함수만 쓴다."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "sglab"))
import probe_deliverable as pd  # noqa: E402


class TestUrlVariants:
    def test_no_param_has_no_variants(self):
        assert pd.url_variants("/items") == {}

    def test_converter_param_is_filled_with_edge_values(self):
        v = pd.url_variants("/<int:item_id>/edit")
        assert v["큰 값"] == f"/{pd.BIG_ID}/edit" and v["음수"] == "/-1/edit" and v["문자"] == "/abc/edit"

    def test_plain_and_multiple_params(self):
        v = pd.url_variants("/u/<name>/p/<int(min=1):pid>")
        assert v["0"] == "/u/0/p/0"


class TestFormFields:
    def test_finds_names_in_order_without_duplicates(self):
        html = '<form><input type="text" name="a"><textarea name="b"></textarea><select name="c"></select><input name="a"></form>'
        assert pd.form_fields(html) == ["a", "b", "c"]

    def test_no_form(self):
        assert pd.form_fields("<p>hi</p>") == []


class TestPayloads:
    def test_uses_given_fields_only(self):
        p = pd._payloads(["title", "body"])
        assert set(p["NUL 문자"]) == {"title", "body"} and p["필드 없음"] == {} and list(p["첫 필드만"]) == ["title"]

    def test_falls_back_when_no_fields(self):
        assert pd._payloads([])["HTML"] == {"name": "<script>alert(1)</script>"}


class TestFailures:
    def test_info_keys_are_ignored(self):
        assert pd.failures({"GET 경로 수": 503, "폼 필드": ["5x"], "검색 인자": None, "a": 200}) == []

    def test_5xx_and_exceptions_fail(self):
        assert pd.failures({"a": 500, "b": "예외:X", "c": [200, 503], "d": 404}) == ["a", "b", "c"]


class TestNoMemoAssumptions:
    def test_source_has_no_memo_specific_strings(self):
        src = Path(pd.__file__).read_text(encoding="utf-8")
        for word in ("memos", "/create", "memo.db", "/edit\"", "총"):
            assert word not in src, word
