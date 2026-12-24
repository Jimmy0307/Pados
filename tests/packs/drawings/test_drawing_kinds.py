# SPDX-License-Identifier: AGPL-3.0-only
"""The two kinds of work: what the files say, in both languages, and that nothing of a drawing can run or hide in them."""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ElementTree
from dataclasses import replace
from typing import Any

import pytest

from pados.packs.drawings.words import WORDS
from pados.packs.extraction.quotes import quote_report
from pados.packs.extraction.work_kinds import to_markdown
from pados.project_knowledge.units import anchor_label
from pados.work_kinds.contract import Document, Outcome, ToolInput, ToolRefused, ToolResult
from pados.work_kinds.inputs import bind, clean
from pados.work_kinds.records import checked_record
from tests.packs.drawings import drawing_files as dxf
from tests.work_kinds.test_work_kinds import INTERNAL, Reader, document, kind


def _document(tags: Any, name: str = "底板.dxf") -> Document:
    return document(name, dxf.text(tags))


def _report(tags: Any, language: str = "zh") -> ToolResult:
    tool = kind("DRAWING_REPORT").tool
    assert tool is not None
    return tool(ToolInput("檢查", "", {"language": language}, {"drawing": (_document(tags),)}))


def _compare(before: Any, after: Any, language: str = "en") -> tuple[ToolResult, dict[str, list[list[str]]]]:
    tool = kind("DRAWING_COMPARE").tool
    assert tool is not None
    made = tool(ToolInput("P-100", "", {"language": language}, {"before": (_document(before),), "after": (replace(_document(after), version=2),)}))
    return made, json.loads(made.files["result.json"])["changes"]


def _rows(data: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def test_the_report_has_every_file_and_names_the_source_everywhere() -> None:
    made = _report(dxf.plate())
    assert made.outcome is Outcome.COMPLETE
    assert set(made.files) == {item.name for item in kind("DRAWING_REPORT").outputs}
    sha = _document(dxf.plate()).sha256
    assert all(sha in made.files[name].decode("utf-8-sig") for name in made.files if name != "preview.svg")
    parts = _rows(made.files["parts.csv"])
    bolt = next(row for row in parts if row["block"] == "BOLT")
    assert (bolt["quantity_model_space"], bolt["attribute SIZE"], bolt["layers"], bolt["handles"]) == ("4", "M8x20", "PARTS", "B0 B1 B2 B3")
    assert any(row["attribute 圖名"] == "底板" and row["handles"] == "C1" for row in parts)
    assert {"handle": "D1", "layer": "NOTES", "text": "未注公差 ±0.1"}.items() <= next(row for row in _rows(made.files["texts.csv"]) if row["handle"] == "D1").items()
    assert [(row["measured"], row["overridden_text"]) for row in _rows(made.files["dimensions.csv"])] == [("100", ""), ("20", "Ø20 H7")]
    result = json.loads(made.files["result.json"])
    assert result["units"]["code"] == 4 and result["source"]["sha256"] == sha and len(result["texts"]) == 11


@pytest.mark.parametrize(("language", "said"), [
    ("zh", ["公釐 (mm)", "Ø20 H7", "3D 實體", "外部參考，內容未讀取：site-plan.dwg", "處理碼", "沒有使用 AI", "不列印"]),
    ("en", ["millimetres (mm)", "Ø20 H7", "3D solid", "external reference, its content was not read: site-plan.dwg", "Handle", "No AI was used", "not plotted"])])
def test_the_report_is_readable_in_both_languages(language: str, said: list[str]) -> None:
    text = _report(dxf.plate(), language).files["report.md"].decode()
    assert all(words in text for words in said) and "None" not in text.replace("None.", "") and "{" not in text


def test_both_languages_have_the_same_sentences() -> None:
    def keys(value: Any) -> Any:
        return {key: keys(item) for key, item in value.items()} if isinstance(value, dict) else len(value) if isinstance(value, tuple) else 0

    assert keys(WORDS["zh"]) == keys(WORDS["en"])


def test_units_that_are_not_stated_are_said_and_not_guessed() -> None:
    plain = dxf.drawing([dxf.line("1", 0, 0, 1, 1)], head=dxf.header(MEASUREMENT=[(70, 1)]))
    assert "檔案沒有寫明，PADOS 不猜測" in _report(plain).files["report.md"].decode()


@pytest.mark.parametrize("tags", [
    dxf.drawing([dxf.words("1", "a")], end=False), dxf.drawing([dxf.insert("1", "A")], [dxf.block("A", dxf.insert("2", "A"))]),
    dxf.drawing([dxf.line("1", "nan", 0, 1, 1)]), dxf.drawing([dxf.words("1", b"\xa4\x40")])], ids=["cut-off", "endless", "not-a-number", "damaged-text"])
def test_a_drawing_that_could_not_be_read_in_full_is_no_complete_result(tags: Any) -> None:
    made = _report(tags)
    assert made.outcome is Outcome.PARTIAL and made.evidence["notices"] and "## 請注意" in made.files["report.md"].decode()


def test_every_notice_and_reason_of_the_reader_has_a_sentence() -> None:
    from pados.packs.drawings import facts

    source = open(facts.__file__, encoding="utf-8").read()
    listed = source[source.index("    found = {\n        \"END_MISSING\""):]
    notices = {*re.findall(r'"([A-Z_]+)": ', listed), "UNSEEN_SIGNS"}
    assert len(notices) == 20 and notices - {"SECTIONS_NOT_READ"} == set(WORDS["zh"]["notice"])
    assert {*facts._NOT_READ.values(), "OTHER"} == set(WORDS["zh"]["why"])


def test_the_preview_is_only_lines_and_words() -> None:
    evil = '</text><script>alert(1)</script><a href="http://x">&'
    made = _report(dxf.drawing([dxf.words("1", evil, x=5), dxf.line("2", 0, 0, 9, 9), dxf.words("3", "=cmd()|x")], [dxf.block(evil)]))
    root = ElementTree.fromstring(made.files["preview.svg"])
    assert {element.tag.rpartition("}")[2] for element in root.iter()} == {"svg", "title", "rect", "path", "g", "text"}
    assert not [key for element in root.iter() for key in element.attrib if key.startswith("on") or "href" in key]
    assert evil in [element.text for element in root.iter()]
    assert "<script>" not in made.files["report.md"].decode() and _rows(made.files["texts.csv"])[1]["text"] == "'=cmd()|x"


def test_a_drawing_with_very_much_content_stays_inside_the_limit_of_a_result() -> None:
    names = [f"第{n}層" for n in range(400)]
    tags = dxf.drawing([dxf.words(f"{n:X}", f"零件說明 {n} " * 3, names[n % 400], n % 90, n // 90) for n in range(12_000)])
    made = _report(tags)
    assert sum(map(len, made.files.values())) < 8 * 1024 * 1024 and "`texts.csv`" in made.files["report.md"].decode()


# --- compare ----------------------------------------------------------------------------------------------------------
def test_two_versions_show_what_was_added_removed_and_changed() -> None:
    after = dxf.plate(bolts="M10x25", title="底板 B", override="%%c22 H7")
    made, changes = _compare(dxf.plate(), after)
    assert made.outcome is Outcome.COMPLETE and changes["layers"] == [] and changes["file"] == []
    assert ["CHANGED", "ATTRIB 圖名", "model space, 0, C11", "底板", "底板 B"] in changes["texts"]
    assert sum(1 for change in changes["texts"] if change[3:] == ["M8x20", "M10x25"]) == 4
    assert changes["dimensions"] == [["CHANGED", "diameter", "model space, DIM, E2", "20 [Ø20 H7], Style: ISO", "20 [Ø22 H7], Style: ISO"]]
    text = made.files["comparison.md"].decode()
    assert "**The shapes and their positions are not compared**" in text and "Shapes, positions, rotations and scales" in text and "3D solid" in text and "| Texts | 0 | 0 | 5 | 0 |" in text


def test_layers_blocks_types_and_units_are_compared_by_name() -> None:
    before = dxf.drawing([dxf.line("1", 0, 0, 1, 1, "A"), dxf.insert("2", "B")], [dxf.block("B")], dxf.header(INSUNITS=[(70, 4)]))
    after = dxf.drawing([dxf.line("1", 0, 0, 1, 1, "a"), dxf.line("3", 0, 0, 1, 1, "C"), dxf.insert("2", "b"), dxf.insert("4", "B")], [dxf.block("B")])
    _, changes = _compare(before, after)
    assert [(change[0], change[1]) for change in changes["layers"]] == [("CHANGED", "0"), ("ADDED", "C")]
    assert changes["blocks"] == [["CHANGED", "B", "", "1 / 1 / 0 / 0", "2 / 2 / 0 / 0"]]
    assert changes["file"][0][1:] == ["Drawing unit", "", "millimetres (mm)", "not stated in the file; PADOS does not guess"]
    assert ["CHANGED", "LINE", "", "1 / 0 / 0", "2 / 0 / 0"] in changes["types"]


def test_new_handles_alone_are_no_change_and_the_same_file_is_named() -> None:
    texts = ["a", "b", "b"]
    old = dxf.drawing([dxf.words(f"{n}", text) for n, text in enumerate(texts, start=1)])
    new = dxf.drawing([dxf.words(f"F{n}", text) for n, text in enumerate(reversed(texts))])
    made, changes = _compare(old, new)
    text = made.files["comparison.md"].decode()
    assert changes["texts"] == [] and made.evidence["cannot_tell"] == {"texts": 3} and "| Texts | 0 | 0 | 0 | 3 |" in text
    assert "Cannot tell whether values changed places: 3 items" in text[text.index("## Texts\n"):text.index("## Dimensions\n")]
    assert "No difference" not in text[text.index("## Texts\n"):text.index("## Dimensions\n")]
    made, changes = _compare(old, old)
    assert not any(changes.values()) and made.evidence["cannot_tell"] == {} and "exactly the same content" in made.files["comparison.md"].decode()
    one_less = dxf.drawing([dxf.words("1", "a"), dxf.words("2", "b")])
    assert [change[0] for change in _compare(old, one_less)[1]["texts"]] == ["REMOVED"]


def test_a_handle_that_two_texts_share_loses_no_change() -> None:
    old = dxf.drawing([dxf.words("1", "a"), dxf.words("1", "b")])
    new = dxf.drawing([dxf.words("1", "c"), dxf.words("1", "d"), dxf.words("1", "e")])
    found = _compare(old, new)[1]["texts"]
    assert {change[3] for change in found} - {""} == {"a", "b"} and {change[4] for change in found} - {""} == {"c", "d", "e"}


# --- a drawing as a document ------------------------------------------------------------------------------------------
def test_the_words_of_a_drawing_are_passages_with_place_layer_and_handle() -> None:
    found = _document(dxf.plate())
    labels = {anchor_label(dict(passage.anchor)): passage.text for passage in found.passages}
    assert labels["model space, layer NOTES, handle D1"] == "未注公差 ±0.1"
    assert labels["model space, layer DIM, handle E2"] == "Ø20 H7" and "圖名: 底板" in labels["model space, layer 0, handles C10 to C11"]
    assert "OUTLINE" in labels["names of layers"] and "BOLT" in labels["names of blocks"]


def test_a_drawing_can_be_quoted_and_turned_into_markdown_like_any_document() -> None:
    found = _document(dxf.plate())
    quotes = quote_report(ToolInput("q", "", {"terms": "未注公差", "language": "en"}, {"documents": (found,)}))
    assert quotes.outcome is Outcome.COMPLETE and "model space, layer NOTES, handle D1" in quotes.files["quotes.md"].decode()
    markdown = to_markdown(ToolInput("m", "", {}, {"documents": (found,)})).files["documents.md"].decode()
    assert "3D solids and surfaces" in markdown and "未注公差" in markdown


def test_only_a_drawing_that_kept_its_record_is_accepted() -> None:
    values = {"drawing": [{"document_id": "d-1", "version": 1}], "language": "zh"}
    own = kind("DRAWING_REPORT")
    kept = bind(own, values, project_id="p", level=lambda: INTERNAL, reader=Reader(format="DXF"))
    assert kept["drawing"][0]["source_sha256"] == "d" * 64
    for change, code in (({"format": "DXF", "source_sha256": None}, "WORK_DOCUMENT_IMPORT_AGAIN"), ({}, "WORK_DOCUMENT_FORMAT_NOT_SUPPORTED")):
        with pytest.raises(Exception, match=code):
            bind(own, values, project_id="p", level=lambda: INTERNAL, reader=Reader(**change))
    with pytest.raises(Exception, match="WORK_INPUT_MISSING"):
        clean(kind("DRAWING_COMPARE"), {"before": values["drawing"], "language": "zh"})
    other = replace(_document(dxf.plate()), passages=document("a.md", "x").passages)
    tool = own.tool
    assert tool is not None
    with pytest.raises(ToolRefused, match="WORK_DOCUMENT_IMPORT_AGAIN"):
        tool(ToolInput("t", "", {}, {"drawing": (other,)}))


@pytest.mark.parametrize("value", [None, [], {"a": float("nan")}, {"a": {1: 2}}, {"a": b"x"}, {"a": [[[[[[[[[[1]]]]]]]]]]}])
def test_a_record_that_is_no_plain_value_is_refused(value: Any) -> None:
    with pytest.raises(ValueError, match="RECORD"):
        checked_record(value)
    assert checked_record({"a\0": ["b\0", 1, 1.5, None, True]}, lambda text: text.replace("\0", "")) == {"a": ["b", 1, 1.5, None, True]}
