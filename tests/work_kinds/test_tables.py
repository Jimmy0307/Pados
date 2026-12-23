# SPDX-License-Identifier: AGPL-3.0-only
"""The shared table reader, the number field, the check of typed values, and the quote report."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from pados.packs.extraction.quotes import QUOTE_REPORT
from pados.work_kinds import inputs, tables
from pados.work_kinds.contract import (
    Document,
    FieldKind,
    InputField,
    Label,
    Outcome,
    Passage,
    ToolRefused,
    ToolResult,
)
from pados.work_kinds.inputs import InputRefused
from pados.work_kinds.tables import check_table, read_table
from pados.work_kinds.writing import csv_file, xml_text
from tests.work_kinds.test_work_kinds import document, given, kind


def test_a_document_and_the_same_table_pasted_are_equal() -> None:
    source = "name,a,b\nx,1,2\ny,,4\n"
    imported, typed = read_table(given("document", document("t.csv", source))), check_table({"table": source})
    assert typed is not None and (imported.header, imported.rows) == (typed.header, typed.rows)
    assert imported.at(1, 1) == typed.at(1, 1) == "B3"


@pytest.mark.parametrize(("table", "code"), [
    ("a,b", "TABLE_TOO_FEW_ROWS"), ("a,b\n1,2,3", "TABLE_ROW_LENGTH"), ("a,a\n1,2", "TABLE_HEADER_REPEATED"),
    ("a,,c\n1,2,3", "TABLE_HEADER_EMPTY"), ('a,"b\n1,2', "TABLE_NOT_READABLE")])
def test_a_typed_table_is_refused_before_anything_is_stored(table: str, code: str) -> None:
    with pytest.raises(InputRefused, match=code):
        inputs.clean(kind("DATA_SUMMARY"), {"table": table, "language": "en"})


def number_kind() -> Any:
    field = InputField("n", FieldKind.NUMBER, Label("數", "n"), 10, minimum=-2)
    return replace(kind("DATA_SUMMARY"), inputs=(field,), check=None)


@pytest.mark.parametrize("value", ["0", "-2", "10", "3.25"])
def test_a_number_is_kept_as_it_was_typed(value: str) -> None:
    assert inputs.clean(number_kind(), {"n": value}) == {"n": value}


@pytest.mark.parametrize("value", ["10.1", "-3", "1e1", "abc", "٣", "1,0", 5, True, ["1"]])
def test_a_number_outside_the_field_is_refused(value: Any) -> None:
    with pytest.raises(InputRefused):
        inputs.clean(number_kind(), {"n": value})


def quote(*names_and_texts: tuple[str, str], words: str, **values: Any) -> ToolResult:
    assert QUOTE_REPORT.tool is not None
    documents = [document(name, text) for name, text in names_and_texts]
    return QUOTE_REPORT.tool(given("documents", *documents, terms=words, language="en", **values))


def test_quotes_are_exact_have_a_place_and_name_the_file() -> None:
    found = quote(("a.md", "# H\n\nThe Pump failed twice.\n"), ("b.txt", "No pumps here.\nA pump."), words="pump")
    report = found.files["quotes.md"].decode()
    assert found.outcome is Outcome.COMPLETE and "The Pump failed twice." in report and "SHA-256" in report
    assert "a.md" in report and "b.txt" in report


def test_a_word_without_a_quote_makes_the_report_partial() -> None:
    found = quote(("a.md", "The pump failed."), words="pump\nvalve")
    assert found.outcome is Outcome.PARTIAL and "valve" in found.files["quotes.md"].decode()


def test_words_must_be_given() -> None:
    with pytest.raises(ToolRefused, match="WORK_INPUT_MISSING"):
        quote(("a.md", "x"), words=" \n ")


def test_cells_that_look_like_formulas_are_defused_and_xml_is_escaped() -> None:
    assert csv_file([("=1+1", "-2", "@x")]).decode("utf-8-sig") == "'=1+1,-2,'@x\r\n"
    assert xml_text("<a b='\"&\x00") == "&lt;a b=&#39;&quot;&amp;\ufffd"


@pytest.mark.parametrize("data", ["a,b,c\n,2,3\n1,,3\n1,2,\n,,3\n", "a,,c\n,2,3\n1,,3\n1,2,\n,,3\n"])
def test_empty_cells_of_an_imported_csv_stay_empty_and_in_their_column(data: str) -> None:
    rows = tables.rows_of(document("t.csv", data))
    assert all(row.certain for row in rows)
    assert [row.cells for row in rows[1:]] == [("", "2", "3"), ("1", "", "3"), ("1", "2", ""), ("", "", "3")]


def test_a_row_of_another_length_is_not_read_as_more_lines_of_the_row_before() -> None:
    rows = tables.rows_of(document("t.csv", "a,b,c\n1,2,x\n4,5\n"))
    assert not all(row.certain for row in rows)


def test_a_sheet_cell_that_starts_with_a_new_line_keeps_its_place() -> None:
    passage = Passage(1, {"kind": "cells", "sheet": "S"}, "S", "A1: a | B1: b\nA2:\nx y | B2: 2")
    rows = tables.rows_of(Document("d", 1, "t", "t.xlsx", "Excel", "0" * 64, (passage,)))
    assert [row.cells for row in rows] == [("a", "b"), ("x y", "2")]
