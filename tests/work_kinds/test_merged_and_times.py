# SPDX-License-Identifier: AGPL-3.0-only
"""Merged cells, lengths of time, a lone 1.234 beside semicolons, and small numbers: read as the person sees them, or refused
with the place. Every file goes through the real import parser and the registered tools."""
from __future__ import annotations

import json
import math
from fractions import Fraction
from random import Random
from typing import Any

import pytest

from pados.packs.statistics.describe import numbers, pearson
from pados.project_knowledge import parsers
from pados.project_knowledge.extraction import _source
from pados.project_knowledge.errors import KnowledgeError
from pados.work_kinds.contract import Document, Outcome, ToolRefused
from pados.work_kinds.tables import read_table
from tests.project_knowledge.files import R, RELS, S, cell, docx, package
from tests.work_kinds.test_exact_reading import number, run
from tests.work_kinds.test_work_kinds import document, given


def sheet(rows: list[list[Any]], *merged: str, before: str = "", numbered: int = 1) -> str:
    lines = "".join(f'<row r="{at}">' + "".join(
        cell(f"{'ABCDEF'[place]}{at}", value) if isinstance(value, str) else number(f"{'ABCDEF'[place]}{at}", value)
        for place, value in enumerate(row) if value is not None) + "</row>" for at, row in enumerate(rows, start=numbered))
    areas = "".join(f'<mergeCell ref="{area}"/>' for area in merged)
    return f"<worksheet {S}>{before}<sheetData>{lines}</sheetData>{f'<mergeCells>{areas}</mergeCells>' if merged else ''}</worksheet>"


def book(*sheets: str, properties: str = "", formats: tuple[str, ...] = ()) -> bytes:
    names = "".join(f'<sheet name="S{n}" sheetId="{n}" r:id="rId{n}"/>' for n, _ in enumerate(sheets, start=1))
    rels = "".join(f'<Relationship Id="rId{n}" Type="t" Target="worksheets/sheet{n}.xml"/>' for n, _ in enumerate(sheets, start=1))
    styles = "".join(f'<numFmt numFmtId="{170 + n}" formatCode="{code}"/>' for n, code in enumerate(formats))
    used = "".join(f'<xf numFmtId="{170 + n}"/>' for n, _ in enumerate(formats))
    return package({
        "xl/workbook.xml": f"<workbook {S} {R}>{properties}<sheets>{names}</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{RELS}">{rels}<Relationship Id="st" Type="t" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": f'<styleSheet {S}><numFmts>{styles}</numFmts><cellXfs><xf numFmtId="0"/>{used}</cellXfs></styleSheet>',
        **{f"xl/worksheets/sheet{n}.xml": content for n, content in enumerate(sheets, start=1)}})


def refusal(name: str, *documents: Document, **values: Any) -> tuple[str, str]:
    with pytest.raises(ToolRefused) as caught:
        run(name, *documents, **values)
    return caught.value.code, caught.value.where


# --- merged cells -----------------------------------------------------------------------------------------------------
TEAMS = [["team", "score"], ["A", 10], [None, 20], [None, 30], ["B", 5]]


@pytest.mark.parametrize(("rows", "area"), [
    (TEAMS, "A2:A4"), ([["n", "q1", "q2"], ["a", 100, None], ["b", 10, 20]], "B2:C2"),
    ([["v", "w"], ["a", 1], ["b", 2]], "A3:A6"),  # goes on below the last row with content
    ([["name", None], ["a", 1], ["b", 2]], "A1:B1"), ([["name", "v"], [None, 1], ["b", 2]], "A1:A2")])
def test_a_merge_that_reaches_the_table_is_refused_with_its_place(rows: list[list[Any]], area: str) -> None:
    source = document("t.xlsx", book(sheet(rows, area)))
    for kind in ("DATA_SUMMARY", "SPREADSHEET_TO_CSV"):
        assert refusal(kind, source, language="en") == ("TABLE_CELLS_MERGED", area)
    assert "MERGED_CELLS_FOUND:1" in source.warnings


def test_no_decision_method_drops_the_covered_rows() -> None:
    source = document("t.xlsx", book(sheet([["n", "a", "d"], ["x", 1, "lo"], ["y", 2, None], ["z", 3, "hi"]], "C2:C3")))
    criteria = [{"column": "a", "direction": "GAIN", "order": ""}]
    assert refusal("DRSA_RULES", source, decision="d", classes="lo,hi", criteria=criteria, missing="DROP", language="en") == (
        "TABLE_CELLS_MERGED", "C2:C3")


TITLED = [["Scores of the year", None, None], [None], ["team", "score", "2024"], ["A", 10, 1], ["B", 30, 2]]


@pytest.mark.parametrize(("language", "words"), [("en", "Row 1 is a merged title"), ("zh", "第 1 列是合併的標題")])
def test_a_merged_title_does_not_block_and_the_report_says_so(language: str, words: str) -> None:
    source = document("t.xlsx", book(sheet(TITLED, "A1:C2")))
    table = read_table(given("document", source))
    assert (table.header, table.numbers) == (("team", "score", "2024"), (4, 5))
    found = run("DATA_SUMMARY", source, language=language)
    report = found.files["summary.md"].decode()
    assert found.outcome is Outcome.COMPLETE and words in report and "3" in report
    assert json.loads(found.files["summary.json"])["input"]["title_rows"] == [1]
    copied = run("SPREADSHEET_TO_CSV", source)
    assert "Scores of the year" in copied.files["table.csv"].decode() and "1 merged" in copied.files["notes.txt"].decode()


def test_a_merged_heading_above_data_is_not_taken_for_a_title() -> None:
    source = document("t.xlsx", book(sheet([["Team", None], ["a", 1], ["b", 2]], "A1:B1")))
    assert refusal("DATA_SUMMARY", source, language="en") == ("TABLE_CELLS_MERGED", "A1:B1")


def test_a_merge_elsewhere_does_not_block_a_table() -> None:
    plain = sheet([["v"], [1], [2]])
    source = document("t.xlsx", book(plain, sheet(TEAMS, "A2:A4")))
    assert len(read_table(given("document", source, sheet="S1")).rows) == 2
    assert len(read_table(given("document", document("u.xlsx", book(sheet([["v"], [1], [2]], "D2:D5", "A9:B9"))))).rows) == 2


def test_a_merge_far_down_a_long_sheet_is_found() -> None:
    rows: list[list[Any]] = [["team", "note"], *([f"t{n}", "word " * 40] for n in range(400))]
    source = document("t.xlsx", book(sheet(rows, "A300:A302")))
    assert len(source.passages) > 3 and refusal("DATA_SUMMARY", source, language="en")[0] == "TABLE_CELLS_MERGED"


@pytest.mark.parametrize("area", ["A2:", "4", "B3:A2", "A0:A4", "A1:XFE1"])
def test_a_damaged_merge_is_refused(area: str) -> None:
    with pytest.raises(parsers.ParseRefused) as caught:
        parsers.parse("xlsx", book(sheet(TEAMS, area)))
    assert caught.value.code == "KNOWLEDGE_FILE_MALFORMED"


@pytest.mark.parametrize("merged", [None, [[1, 1, 1]], [[2, 1, 1, 1]], [["1", 1, 2, 1]], [[1, 1, 2, True]], "A1"])
def test_the_answer_of_the_worker_is_checked(merged: Any) -> None:
    good = {"rows": [[1, [[1, "t", "a"]]]], "merged": [[1, 1, 2, 1]]}
    assert _source("cells", good) == good
    with pytest.raises(KnowledgeError):
        _source("cells", {**good, "merged": merged})


def test_merged_cells_of_a_word_table_are_named_at_the_import() -> None:
    first = '<w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc>'
    wide = '<w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr><w:p><w:r><w:t>B</w:t></w:r></w:p></w:tc>'
    assert parsers.parse("docx", docx(f"<w:tbl><w:tr>{first}{wide}</w:tr></w:tbl>")).warnings == ["MERGED_CELLS_FOUND:2"]


# --- lengths of time, and a time of day in a workbook that counts from 1904 -------------------------------------------
def timed(value: str, code: str, properties: str = "") -> Document:
    return document("t.xlsx", book(sheet([["v"], [1]]).replace('<c r="A2">', '<c r="A2" s="1">').replace("<v>1</v>", f"<v>{value}</v>"),
                                   formats=(code,), properties=properties))


@pytest.mark.parametrize(("value", "code", "shown"), [
    ("1.5", "[h]:mm", "36:00:00"), ("0.5", "[mm]:ss", "12:00:00"), ("-0.25", "[h]:mm:ss", "-6:00:00"), ("41.0000115740741", "[ss]", "984:00:01"),
    ("0.00000578703703703704", "[ss].000", "0:00:00.500")])
def test_a_length_of_time_is_shown_as_one_and_is_no_number(value: str, code: str, shown: str) -> None:
    source = timed(value, code)
    table = read_table(given("document", source))
    assert (table.rows, table.number(0, 0)) == (((shown,),), None) and f"A2: {shown}" in source.passages[0].text
    report = run("DATA_SUMMARY", source, language="en").files["summary.md"].decode()
    assert "a length of time" in report and "A2" in report


@pytest.mark.parametrize(("code", "value", "shown"), [
    ("h:mm", "0.5", "12:00:00"), ("mm:ss", "0.5", "12:00:00"), ("h:mm AM/PM", "0.25", "06:00:00"),
    ("yyyy/m/d h:mm", "0.5", "1904-01-01 12:00:00"), ("h:mm", "1.5", "1904-01-02 12:00:00")])
def test_a_time_of_day_in_a_1904_workbook_is_no_date(code: str, value: str, shown: str) -> None:
    assert read_table(given("document", timed(value, code, '<workbookPr date1904="1"/>'))).rows == ((shown,),)


def test_rows_that_exist_are_seen_although_the_unused_ones_are_hidden() -> None:
    """``zeroHeight`` hides the rows that the file does not hold (XlsxWriter ``hide_unused_rows``; LibreOffice shows it so)."""
    before = '<sheetFormatPr defaultRowHeight="15" zeroHeight="1"/>'
    whole = sheet([["v"], [1], [2]], before=before)
    assert document("t.xlsx", book(whole)).warnings == ()
    assert document("t.xlsx", book(whole.replace('<row r="3">', '<row r="3" hidden="1">'))).warnings == ("HIDDEN_ROWS_INCLUDED:1",)


# --- numbers ----------------------------------------------------------------------------------------------------------
def test_a_lone_group_after_a_point_is_ambiguous_beside_semicolons() -> None:
    for text in ("city;people\na;1.234\nb;5.600\n", "city;people\na;-1.234\n"):
        assert refusal("DATA_SUMMARY", document("t.csv", text), language="en") == (
            "TABLE_NUMBER_AMBIGUOUS", f"B2 ({text.splitlines()[1][2:]})")
        assert refusal("DATA_SUMMARY", table=text, language="en")[0] == "TABLE_NUMBER_AMBIGUOUS"


@pytest.mark.parametrize("text", ["a;b\nx;1.234\ny;0.5\n", "a;b\nx;1.234\ny;2.50\n", "a;b\nx;1.234\ny;1234.567\n", "a;b\nx;1.234\ny;1,234.5\n",
                                  "a;b\nx;1.234\ny;.5\n", "a,b\nx,1.234\ny,5.600\n", "a\tb\nx\t1.234\n"])
def test_another_cell_or_another_sign_settles_the_point(text: str) -> None:
    assert read_table(given(table=text)).number(0, 1) == Fraction("1.234")


@pytest.mark.parametrize("text", ["1'234", "1’234", "$100", "5%", "NT$5", "(500)", "−5", "1 234", "1\u00a0234", "€ 1,234.50"])
def test_the_report_says_why_a_marked_number_became_text(text: str) -> None:
    report = run("DATA_SUMMARY", table=f"n\tv\na\t{text}\nb\t3", language="en").files["summary.md"].decode()
    assert "a sign beside the digits" in report and "B2" in report


@pytest.mark.parametrize("text", ["A-100", "12 kg", "5 % off", "B(2)", "2024-01-02", "10:30", "()", "%"])
def test_other_texts_with_digits_need_no_note(text: str) -> None:
    assert "a sign beside" not in run("DATA_SUMMARY", table=f"n\tv\na\t{text}\nb\t3", language="en").files["summary.md"].decode()


def test_the_deviation_of_tiny_and_huge_numbers_is_no_zero() -> None:
    for scale in (Fraction(1, 10**170), Fraction(1, 10**300), Fraction(10**15), Fraction(1)):
        found = numbers([scale, 2 * scale, 3 * scale])
        assert found is not None and found.deviation == pytest.approx(float(scale), rel=1e-15, abs=0)
    same = numbers([Fraction(3), Fraction(3)])
    assert same is not None and same.deviation == 0.0


def test_a_correlation_far_from_zero_is_exact() -> None:
    random = Random(7)
    for base in (0, 10**9, 999_999_999_999_000):
        x = [random.randint(0, 9) for _ in range(20)]
        y = [random.randint(0, 9) for _ in range(20)]
        mean_x, mean_y = Fraction(sum(x), 20), Fraction(sum(y), 20)
        both = sum((a - mean_x) * (b - mean_y) for a, b in zip(x, y, strict=True))
        size = sum((a - mean_x) ** 2 for a in x) * sum((b - mean_y) ** 2 for b in y)
        found = pearson([base + Fraction(a, 1000) for a in x], [base + Fraction(b, 1000) for b in y])
        assert found == pytest.approx(float(both) / math.sqrt(float(size)), abs=1e-12)
    assert pearson([Fraction(2)] * 3, [Fraction(n) for n in range(3)]) is None
    assert pearson([Fraction(n) for n in range(3)], [Fraction(-n) for n in range(3)]) == -1.0


# --- a file that is nested without end --------------------------------------------------------------------------------
def test_a_deeply_nested_file_ends_in_a_code() -> None:
    deep = "<w:sdt><w:sdtContent>" * 5000 + "<w:p/>" + "</w:sdtContent></w:sdt>" * 5000
    with pytest.raises(parsers.ParseRefused) as caught:
        parsers.parse("docx", docx(deep))
    assert caught.value.code == "KNOWLEDGE_EXPANSION_LIMIT"
