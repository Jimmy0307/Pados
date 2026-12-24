# SPDX-License-Identifier: AGPL-3.0-only
"""A quote proves something only when it stands in the document as whole words and whole numbers."""
from __future__ import annotations

import csv
import io
import json

import pytest

from pados.packs.extraction.evidence_pack import evidence_pack, read_facts
from pados.work_kinds.contract import ToolInput
from tests.work_kinds.test_work_kinds import document


def _fact(text: str, quote: str):  # type: ignore[no-untyped-def]
    [found] = read_facts([{"topic": "t", "value": "v", "quote": quote, "document": "D1"}], [document("a.txt", text)])
    return found


@pytest.mark.parametrize(("text", "quote"), [
    ("The supplier is unable to ship in May.", "able to ship in May"),
    ("The lot was disapproved by QA.", "approved by QA"),
    ("Defects were found nowhere.", "found now here"),
    ("Line 1 count 4 5 units", "count 45 units"),
    ("Total cost 12500 USD", "cost 1250"),
    ("Total cost 12500 USD", "2500 USD"),
    ("Offset is -5 degrees here", "5 degrees here"), ("Offset is −5 degrees here", "5 degrees here"),
    ("The gap is 12.5 mm wide", "The gap is 12"), ("The gap is 12.5 mm wide", "The gap is 12."), ("The gap is 12.5 mm wide", "5 mm wide"),
    ("It costs 12,500 USD", "It costs 12"), ("It costs 12,500 USD", "500 USD"), ("It costs 12 500 USD", "It costs 12"),
    ("It costs 12 500 USD", "500 USD"), ("Scrap rose to 5% in May", "Scrap rose to 5"), ("Scrap rose to 5 % in May", "Scrap rose to 5"),
    ("The loss was 12 million USD", "The loss was 12"), ("本月的損失約12萬元，已通報", "本月的損失約 12"),
    ("Use 1/2 of the oil", "2 of the oil"), ("Starts at 12:30 sharp", "Starts at 12"), ("Length <5 mm only", "5 mm only"),
    ("They can't ship in May", "They can"), ("All non-conforming parts leave", "conforming parts leave"),
    ("The part-time staff left", "All part"), ("He arrived with parts", "arrived with part"),
    ("The batch count is 12\n500 pieces", "count is 12500 pieces"),
])
def test_a_piece_of_a_word_or_of_a_number_proves_nothing(text: str, quote: str) -> None:
    assert _fact(text, quote).problem in {"QUOTE_NOT_FOUND", "QUOTE_CUTS_A_WORD"}


@pytest.mark.parametrize(("text", "quote"), [
    ("這批產品不合格，需要重工。", "合格，需要重工"), ("供應商無法在五月出貨。", "在五月出貨"), ("此項變更未經客戶核准。", "客戶核准。"),
    ("檢驗結果非常態分布，請注意", "常態分布，請注意"), ("The lot was not approved by QA.", "approved by QA"),
    ("They have never\nshipped in May", "shipped in May")])
def test_a_quote_that_leaves_out_the_negation_before_it_is_refused(text: str, quote: str) -> None:
    assert _fact(text, quote.ljust(6)).problem in {"QUOTE_LEAVES_OUT_A_NEGATION", "QUOTE_TOO_SHORT"}
    assert _fact(text, text).problem is None


@pytest.mark.parametrize(("text", "quote", "note"), [
    ("The pump runs at 40 °C\nin normal use.", "at 40 °C in normal use", ""), ("(able to ship) now", "able to ship", ""),
    ("Offset is -5 degrees here", "-5 degrees here", ""), ("Scrap rose to 5% in May", "rose to 5%", ""), ("It costs 12,500 USD", "12,500 USD", ""),
    ("泵浦在正常使用時\n運轉溫度為 40 度", "正常使用時運轉溫度為40度", ""), ("溫度為40度，正常", "溫度為 40 度", ""),
    ("The ship-\nment left in May", "shipment left in May", "LINE_BREAK_IN_WORD"), ("The ship\nment left in May", "shipment left", "LINE_BREAK_IN_WORD"),
    ("disapproved, later approved by QA.", "approved by QA", ""), ("In 2024 the plant made 300 units.", "made 300 units", "")])
def test_whole_words_are_found_and_a_word_joined_over_a_line_break_is_named(text: str, quote: str, note: str) -> None:
    found = _fact(text, quote)
    assert (found.problem, found.note) == (None, note)


def test_the_report_shows_the_words_around_each_quote() -> None:
    text = "In a test of one day only, the pump runs at 40 degrees, but nobody repeated the test."
    made = evidence_pack(ToolInput("Pump", "", {"facts": [
        {"topic": "T", "value": "40", "quote": "the pump runs at 40 degrees", "document": "D1"},
        {"topic": "Word", "value": "x", "quote": "repeat the test", "document": "D1"}], "language": "en"}, {"documents": (document("a.txt", text),)}))
    report = made.files["evidence-pack.md"].decode()
    assert "one day only," in report and "but nobody repeated" in report
    rows = list(csv.DictReader(io.StringIO(made.files["evidence-pack.csv"].decode("utf-8-sig"))))
    assert "one day only, [the pump runs at 40 degrees], but nobody" in rows[0]["in_the_document"] and rows[1]["in_the_document"] == ""
    assert json.loads(made.files["evidence-pack.json"])["facts"][0]["around"] == rows[0]["in_the_document"]


def test_a_long_quote_is_searched_quickly() -> None:
    text = ("a b " * 30_000)[:-1]
    assert _fact(text, ("a b " * 99) + "c").problem == "QUOTE_NOT_FOUND"
