# SPDX-License-Identifier: AGPL-3.0-only
"""The shared table reader, the number field, the check of typed values, and the quote report."""
from __future__ import annotations

import csv
import io
import json
from dataclasses import replace
from typing import Any

import pytest

from pados.packs.extraction.quotes import QUOTE_REPORT
from pados.work_kinds import inputs, tables
from pados.work_kinds.contract import (
    FieldKind,
    InputField,
    Label,
    Outcome,
    ToolRefused,
    ToolResult,
)
from pados.work_kinds.inputs import InputRefused
from pados.work_kinds.tables import Table, check_table, number_rule, read_table
from pados.work_kinds.writing import csv_file, text_cell, xml_text
from tests.project_knowledge.files import xlsx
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
    rows, separator = tables.read_document(document("t.csv", data))
    assert separator == "," and [row.texts for row in rows[1:]] == [("", "2", "3"), ("1", "", "3"), ("1", "2"), ("", "", "3")]


def refusal(table: Table, row: int, column: int) -> str:
    with pytest.raises(ToolRefused) as caught:
        table.number(row, column)
    return f"{caught.value.code} {caught.value.where}"


def test_a_short_row_is_a_row_of_its_own() -> None:
    for table in (read_table(given("document", document("t.csv", "a,b,c\n1,2,x\n4,5\n"))), check_table({"table": "a,b,c\n1,2,x\n4,5"})):
        assert table is not None and table.rows == (("1", "2", "x"), ("4", "5", ""))


@pytest.mark.parametrize("cell", ["x | B2: 77", "a\nB3: 9", "one\ntwo", "b: 5"])
def test_the_text_of_a_cell_never_makes_a_cell_or_row(cell: str) -> None:
    workbook = xlsx(f'<row r="1"><c r="A1" t="str"><v>a</v></c><c r="B1" t="str"><v>b</v></c></row>'
                    f'<row r="2"><c r="A2" t="str"><v>{cell}</v></c><c r="B2"><v>5</v></c></row>')
    for source in (document("t.csv", f'a,b\n"{cell}",5\n'), document("t.xlsx", workbook)):
        table = read_table(given("document", source))
        assert table.rows == ((cell, "5"),) and table.numbers == (2,)


def test_a_decimal_comma_is_never_a_thousands_sign() -> None:
    table = check_table({"table": "a;b\n0,125;1,234\n3,5;1.234"})
    assert table is not None and table.number(0, 0) is None is table.number(1, 0)
    assert refusal(table, 0, 1) == "TABLE_NUMBER_AMBIGUOUS B2 (1,234)" and refusal(table, 1, 1).endswith("B3 (1.234)")


@pytest.mark.parametrize(("table", "value"), [
    ('a,b\n1,"1,234"', 1234), ("a;b\n1,234,567;1,234", 1234), ("a\tb\n1,234.5\t1,234", 1234), ("a;b\n1;1,234", None),
    ("a\tb\n1\t1,234", None), ('a,b\n"3,5","1,234"', None)])
def test_a_lone_group_is_a_number_only_when_the_table_settles_it(table: str, value: int | None) -> None:
    found = check_table({"table": table})
    assert found is not None
    if value is None:
        assert refusal(found, 0, 1) == "TABLE_NUMBER_AMBIGUOUS B2 (1,234)"
    else:
        assert found.number(0, 1) == value
    assert ("two ways" in number_rule(found.marks, "en")) is (value is None)


def test_the_kinds_of_cells_in_a_workbook() -> None:
    table = read_table(given("document", document("t.xlsx", xlsx(
        '<row r="1"><c r="A1" t="str"><v>a</v></c></row><row r="4"><c r="A4" t="b"><v>1</v></c></row>'
        '<row r="5"><c r="A5"><v>1,234</v></c></row><row r="7"><c r="A7"><v>1E3</v></c></row>'))))
    assert table.rows == (("TRUE",), ("1,234",), ("1E3",)) and table.numbers == (4, 5, 7)
    assert [table.number(row, 0) for row in range(3)] == [None, None, 1000]


@pytest.mark.parametrize("value", ["", "<v/>", "<v></v>"])
def test_a_formula_without_a_saved_value_is_not_an_empty_cell(value: str) -> None:
    source = document("t.xlsx", xlsx(f'<row r="1"><c r="A1" t="str"><v>a</v></c></row><row r="2"><c r="A2"><f>1+1</f>{value}</c></row>'))
    with pytest.raises(ToolRefused) as caught:
        read_table(given("document", source))
    assert (caught.value.code, caught.value.where) == ("TABLE_FORMULA_NOT_SAVED", "A2")
    assert "(formula without a saved value)" in source.passages[0].text


def test_a_document_without_its_cells_is_not_read_from_its_text() -> None:
    source = document("t.csv", "a,b\n1,2\n")
    old = replace(source, passages=tuple(replace(item, source=None) for item in source.passages))
    with pytest.raises(ToolRefused, match="WORK_DOCUMENT_IMPORT_AGAIN"):
        read_table(given("document", old))


def _rows(found: ToolResult) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(found.files["quotes.csv"].decode("utf-8-sig"))))


@pytest.mark.parametrize("filler", ["wonderful ", "well-known 12.5 "])
def test_a_long_quote_is_marked_where_it_is_cut_and_never_inside_a_word(filler: str) -> None:
    text = f"{filler * 60}the pump failed {filler * 60}".strip()
    found = quote(("a.md", text), words="pump")
    (row,) = _rows(found)
    whole = {*filler.split(), "the", "pump", "failed"}
    assert row["quote"] in text and set(row["quote"].split()) <= whole and len(row["quote"]) <= 400 and row["cut"] == "start, end"
    report = found.files["quotes.md"].decode()
    assert f"> … {row['quote']} …" in report and "shortened" in report
    (item,) = json.loads(found.files["quotes.json"])["quotes"]
    assert (item["cut_start"], item["cut_end"]) == (True, True)


def test_only_the_side_that_was_cut_is_marked_and_chinese_is_cut_between_characters() -> None:
    (row,) = _rows(quote(("a.md", "泵浦故障" + "很長的說明" * 100), words="泵浦"))
    assert row["cut"] == "end" and row["quote"].startswith("泵浦故障很長") and len(row["quote"]) > 150
    found = quote(("a.md", "The pump failed twice."), words="pump")
    assert _rows(found)[0]["cut"] == "" and "…" not in found.files["quotes.md"].decode()


def test_an_empty_first_cell_of_a_pasted_table_stays() -> None:
    values = inputs.clean(kind("DATA_SUMMARY"), {"language": "en", "table": "\tq1\tq2\nnorth\t1\t2\n\nsouth\t3\t4\n"})
    table = check_table(values)
    assert table is not None and table.header == ("", "q1", "q2") and table.numbers == (2, 4) and table.at(1, 1) == "B4"


def test_repeated_quotes_are_counted_and_what_was_not_read_is_said() -> None:
    source = replace(document("a.md", "The pump and the other Pump.\n\nNo pump.\n\nMany pumps."), warnings=("NOT_READ:media", "NEW_CODE"))
    assert QUOTE_REPORT.tool is not None
    found = QUOTE_REPORT.tool(given("documents", source, terms="pump\nvalve", language="en"))
    report = found.files["quotes.md"].decode()
    assert "| pump | 2 | 3 |" in report and "found 2 times in this quote" in report and "part does not find parts" in report
    assert "not in the text that was imported" in report and "not read by the import: pictures and media" in report
    assert "NEW\\_CODE" in report


@pytest.mark.parametrize(("cell", "safe"), [
    ("＝1+1", "'＝1+1"), ("＋1", "'＋1"), ("\n=1", "'\n=1"), ("x;=1+1", "x;'=1+1"), ("a; @x", "a; '@x"), ("a;-5", "a;-5"), ("a-b", "a-b")])
def test_more_ways_to_start_a_formula_are_defused(cell: str, safe: str) -> None:
    assert text_cell(cell) == safe
