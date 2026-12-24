# SPDX-License-Identifier: AGPL-3.0-only
"""A value that the file does not state for certain is refused or named in the report: saved formulas, separators, hidden
rows. Every file goes through the real import parser and the registered tools."""
from __future__ import annotations

import json
from typing import Any

import pytest

from pados.project_knowledge import parsers
from pados.work_kinds import inputs
from pados.work_kinds.cells import separator_of
from pados.work_kinds.contract import Document, ToolRefused, ToolResult
from pados.work_kinds.tables import read_table
from tests.project_knowledge.files import R, RELS, S, cell, package, xlsx
from tests.work_kinds.test_work_kinds import document, given, kind

HEAD = '<row r="1">' + "".join(cell(f"{letter}1", name) for letter, name in zip("ABC", ("item", "a", "sum"), strict=True)) + "</row>"
CALC = '<calcPr calcId="124519" fullCalcOnLoad="1"/>'  # as XlsxWriter and openpyxl write it


def number(at: str, value: object, formula: str = "") -> str:
    return f'<c r="{at}">{f"<f>{formula}</f>" if formula else ""}<v>{value}</v></c>'


def body(formula: str = "", saved: object = 0, second: str = "") -> str:
    return (f'{HEAD}<row r="2">{cell("A2", "p")}{number("B2", 1)}{number("C2", saved, formula)}</row>'
            f'<row r="3"{second}>{cell("A3", "q")}{number("B3", 3)}{number("C3", 7)}</row>')


def book(rows: str, *, calc: str = "", names: tuple[str, ...] = ("Data",), columns: str = "") -> bytes:
    sheets = "".join(f'<sheet name="{name}" sheetId="{n}" r:id="rId{n}"/>' for n, name in enumerate(names, start=1))
    rels = "".join(f'<Relationship Id="rId{n}" Type="t" Target="worksheets/sheet{n}.xml"/>' for n, _ in enumerate(names, start=1))
    return package({
        "xl/workbook.xml": f"<workbook {S} {R}><sheets>{sheets}</sheets>{calc}</workbook>",
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{RELS}">{rels}</Relationships>',
        **{f"xl/worksheets/sheet{n}.xml": f"<worksheet {S}>{columns}<sheetData>{rows}</sheetData></worksheet>"
           for n, _ in enumerate(names, start=1)}})


def run(name: str, *documents: Document, **values: Any) -> ToolResult:
    tool = kind(name).tool
    assert tool is not None
    field = "documents" if name == "DOCUMENT_TO_MARKDOWN" else "document"
    return tool(given(field if documents else "", *documents, **values))


def code_of(name: str, *documents: Document, **values: Any) -> str:
    with pytest.raises(ToolRefused) as caught:
        run(name, *documents, **values)
    return caught.value.code


# --- formulas ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("calc", [CALC, '<calcPr fullCalcOnLoad="true"/>', '<calcPr calcCompleted="0"/>'])
def test_the_placeholder_of_a_formula_that_was_never_calculated_is_no_value(calc: str) -> None:
    source = document("t.xlsx", book(body("B2+1"), calc=calc))
    for name in ("DATA_SUMMARY", "SPREADSHEET_TO_CSV"):
        assert code_of(name, source, language="en") == "TABLE_FORMULA_NOT_SAVED"
    assert "without a saved value" in source.passages[0].text and " 0" not in source.passages[0].text


def test_a_saved_formula_is_used_and_every_report_says_that_it_is_as_last_saved() -> None:
    source = document("t.xlsx", book(body("B2+1", 2), calc='<calcPr calcId="191029"/>'))
    said = {"en": "last saved", "zh": "上次儲存"}
    for language, words in said.items():
        found = run("DATA_SUMMARY", source, language=language)
        assert words in found.files["summary.md"].decode()
    assert "FORMULAS_NOT_EVALUATED" in json.loads(run("DATA_SUMMARY", source, language="en").files["summary.json"])["input"]["warnings"]
    assert "last saved" in run("SPREADSHEET_TO_CSV", source).files["notes.txt"].decode()
    square = book('<row r="1">' + cell("B1", "x") + cell("C1", "y") + "</row>" + f'<row r="2">{cell("A2", "x")}{number("B2", 0)}{number("C2", 2, "1+1")}</row>'
                  f'<row r="3">{cell("A3", "y")}{number("B3", 1)}{number("C3", 0)}</row>')
    found = run("DEMATEL_ANALYSIS", document("m.xlsx", square), language="en")
    assert "last saved" in found.files["report.md"].decode()
    assert "FORMULAS_NOT_EVALUATED" in json.loads(found.files["result.json"])["input"]["warnings"]


# --- what separates the cells -----------------------------------------------------------------------------------------
UNCERTAIN = {
    "comma in the last heading": "Nr;Weg;Kraft, N\n1;2;3,5\n2;4,5\n3;2;6,5\n",
    "comma in a title": "Results, 2024\nname;value\nx;1,5\ny;2,5\n",
    "a title that makes the comma even": "Results, 2024\nname;Kraft, N\nx;1,5\ny;2,5\n",
    "a title and a short row": "Results, 2024\nNr;Weg;Kraft, N\n1;2;3,5\n2;4,5\n",
    "one column with commas": "place\nTaipei, Taiwan\nParis\nRome, Italy\n",
    "one column with semicolons": "note\na; b\nc\n",
    "one line with two signs": "Hello, world; again\n",
    "a comma in every text": "Name;Note\nA;foo, bar\nB;baz, qux\n",
}
CERTAIN = {
    "a,b\n1,2\n": ",", "name;value\nx;1,5\ny;2,5\n": ";", "a\tb\nx, y\t2\nz\t3\n": "\t", "x;y\n0;1,5\n": ";",
    "name,note\na,b; c\nd,e\nf,g\n": ",", "a,b,c\n1,2\n3,4,5\n": ",", "x,y\nx,0,1\ny,1,0\n": ",", "only\nwords\n": ",",
    '"a, b"\n"c"\n': ",", '"a"\t"b"\n"1"\t"2"\n': "\t", 'a\tb\n"1"\t"2"\n': "\t",
}


@pytest.mark.parametrize("text", UNCERTAIN.values(), ids=UNCERTAIN.keys())
def test_a_separator_is_not_certain_while_another_sign_gives_a_table_too(text: str) -> None:
    assert separator_of(text)[1] is False
    source = document("t.csv", text)
    for name in ("DATA_SUMMARY", "SPREADSHEET_TO_CSV", "TABLE_TO_EXCEL"):
        assert code_of(name, source, language="en") == "TABLE_SEPARATOR_NOT_CERTAIN"
    with pytest.raises(inputs.InputRefused, match="TABLE_SEPARATOR_NOT_CERTAIN"):
        inputs.clean(kind("DATA_SUMMARY"), {"language": "en", "table": text})


@pytest.mark.parametrize(("text", "separator"), CERTAIN.items())
def test_an_ordinary_file_needs_no_choice(text: str, separator: str) -> None:
    assert separator_of(text) == (separator, True)


def test_a_person_chooses_the_separator_and_the_report_records_it() -> None:
    text = UNCERTAIN["comma in the last heading"]
    for values in ({"table": text}, {}):
        documents = () if values else (document("t.csv", text),)
        found = run("DATA_SUMMARY", *documents, language="en", separator="SEMICOLON", **values)
        record = json.loads(found.files["summary.json"])
        assert [column["name"] for column in record["columns"]] == ["Nr", "Weg", "Kraft, N"]
        assert (record["input"]["separator"], record["input"]["separator_chosen"]) == (";", True)
        assert "semicolon (chosen by you)" in found.files["summary.md"].decode()
    source = document("t.csv", text)
    found = run("SPREADSHEET_TO_CSV", source, separator="SEMICOLON")
    assert found.files["table.csv"].decode("utf-8-sig").splitlines()[1:3] == ['1,2,"3,5"', '2,"4,5",'] and found.evidence["separator"] == ";"
    assert "semicolon (chosen by you)" in found.files["notes.txt"].decode()
    assert run("TABLE_TO_EXCEL", source, separator="SEMICOLON").evidence["separator_chosen"] is True
    assert run("TABLE_TO_EXCEL", source, separator="TAB").evidence["sheets"] == 1


def test_a_choice_against_the_file_reads_the_same_lines_again() -> None:
    text = 'a,b\n"x\ny",2\n,,\n3,"4;5"\n'
    rows = read_table(given("document", document("t.csv", text), separator="COMMA")).rows
    assert rows == (("x\ny", "2"), ("3", "4;5"))
    other = read_table(given("document", document("t.csv", "k;v\n,,\nx;1,5\n"), separator="SEMICOLON"))
    assert (other.header, other.rows, other.numbers) == (("k", "v"), ((",,", ""), ("x", "1,5")), (2, 3))


def test_the_separator_that_was_found_is_in_the_report_too() -> None:
    found = run("DATA_SUMMARY", document("t.csv", "name;value\nx;1,5\ny;2,5\n"), language="en")
    assert "semicolon (found in the text)" in found.files["summary.md"].decode()
    assert "分號（由內容判斷）" in run("DATA_SUMMARY", table="a;b\n1;2\n", language="zh").files["summary.md"].decode()


def test_a_tab_file_with_quoted_cells_is_read() -> None:
    table = read_table(given("document", document("t.csv", '"a"\t"b"\n"1"\t"2"\n"3"\t"4"\n')))
    assert (table.header, table.rows) == (("a", "b"), (("1", "2"), ("3", "4")))


# --- numbers and booleans ---------------------------------------------------------------------------------------------
def test_a_point_beside_groups_of_points_is_ambiguous() -> None:
    table = read_table(given(table="a;b\n1.234;x\n1.234.567;y\n"))
    with pytest.raises(ToolRefused, match="TABLE_NUMBER_AMBIGUOUS"):
        table.number(0, 0)
    assert read_table(given(table="a;b\n1.234;x\n2.5;y\n")).number(0, 0) is not None


@pytest.mark.parametrize(("stored", "shown"), [("1", "TRUE"), ("true", "TRUE"), ("0", "FALSE"), ("false", "FALSE")])
def test_a_boolean_is_read_in_both_spellings(stored: str, shown: str) -> None:
    unit = parsers.parse("xlsx", xlsx(f'<row r="1"><c r="A1" t="b"><v>{stored}</v></c></row>')).units[0]
    assert unit.source["rows"] == [[1, [[1, "b", shown]]]]


def test_another_boolean_is_refused() -> None:
    with pytest.raises(parsers.ParseRefused, match="KNOWLEDGE_FILE_MALFORMED"):
        parsers.parse("xlsx", xlsx('<row r="1"><c r="A1" t="b"><v>yes</v></c></row>'))


# --- what a person does not see in the workbook -----------------------------------------------------------------------
@pytest.mark.parametrize(("data", "code", "words"), [
    (book(body(second=' hidden="1"')), "HIDDEN_ROWS_INCLUDED:1", "1 hidden rows"),
    (book(body(second=' ht="0" customHeight="1"')), "HIDDEN_ROWS_INCLUDED:1", "1 hidden rows"),
    (book(body(), columns='<cols><col min="2" max="16384" hidden="true"/></cols>'), "HIDDEN_COLUMNS_INCLUDED:2", "2 hidden columns"),
    (book(body(), columns='<cols><col min="1" max="1" width="0"/></cols>'), "HIDDEN_COLUMNS_INCLUDED:1", "1 hidden columns"),
], ids=["row", "row without height", "columns", "column without width"])
def test_hidden_rows_and_columns_are_counted_and_named(data: bytes, code: str, words: str) -> None:
    source = document("t.xlsx", data)
    assert code in source.warnings
    found = run("DATA_SUMMARY", source, language="en")
    assert words in found.files["summary.md"].decode() and code in json.loads(found.files["summary.json"])["input"]["warnings"]
    assert words in run("SPREADSHEET_TO_CSV", source).files["notes.txt"].decode()


def test_a_hidden_row_without_content_is_no_news() -> None:
    assert parsers.parse("xlsx", book(body() + '<row r="4" hidden="1"/>')).warnings == []


def test_two_sheets_with_one_name_are_refused() -> None:
    with pytest.raises(parsers.ParseRefused, match="KNOWLEDGE_FILE_MALFORMED"):
        parsers.parse("xlsx", book(body(), names=("Data", "DATA")))
    assert parsers.parse("xlsx", book(body(), names=("Data", "Other"))).units
