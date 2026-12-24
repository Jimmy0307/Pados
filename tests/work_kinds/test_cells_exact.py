# SPDX-License-Identifier: AGPL-3.0-only
"""Random tables with nasty cells, written as CSV, Excel and pasted text, against the cells they were written from.

A tool must give exactly the truth or refuse. The truth is known here before a file exists, and nothing of the reader is
used to make it. The files go through the real import parser and the registered tools.
"""
from __future__ import annotations

import csv
import datetime
import io
import random
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from typing import Any
from xml.sax.saxutils import escape

import pytest

from pados.packs.files.office import read_office
from pados.work_kinds import inputs
from pados.work_kinds.contract import Document, ToolRefused, ToolResult
from pados.work_kinds.tables import Table, read_table
from tests.project_knowledge.files import R, RELS, S, package
from tests.work_kinds.test_work_kinds import document, given, kind

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NUMBERS = {"0": 0, "7": 7, "-3": -3, "12.50": 12.5, "0.125": 0.125, "1.10": 1.1, "1E5": 100000, "2024": 2024, ".5": 0.5,
           "123456789012345": 123456789012345, "1,234,567": 1234567, "1,234.5": 1234.5}
# What each means depends on the rest of the table, so a tool may only read it when the table settles it, else refuse.
OPEN = {"1,234": 1234, "1.234": 1.234, "1.234.567": None}
SIGNS = {",": "COMMA", ";": "SEMICOLON", "\t": "TAB"}
TEXTS = ["0,125", "3,5", "007", "00123", "x | B2: 77", "a\nb", "B2: 5", "A3:", "name: x", "a;b", "a,b", "a\tb", 'say "no"', "=1+1",
         "2026-12-24", "TRUE", "１２", "9" * 20, "|", " | ", "地區", "a | b\nC4: 9", "\u00adsoft", "12%", "-", "_x0041_"]


@dataclass(frozen=True)
class Truth:
    """One cell: how it is written, what a reader must show, and its number."""

    raw: str
    shown: str
    number: Fraction | None = None
    kind: str = "text"


def text_cell(rng: random.Random) -> Truth:
    if rng.random() < 0.15:
        return Truth("", "")
    if rng.random() < 0.2:
        number = rng.randint(-999, 999)
        return Truth(str(number), str(number), Fraction(number))
    raw = rng.choice([*NUMBERS, *TEXTS, *OPEN])
    value = {**NUMBERS, **OPEN}.get(raw)
    return Truth(raw, raw.strip(), None if value is None else Fraction(str(value)))


def sheet_cell(rng: random.Random) -> Truth:
    way = rng.random()
    if way < 0.35:
        number = rng.choice(["0.125", "1234", "1.5E-3", "0.30000000000000004", "-17", "45000"])
        return Truth(number, number, Fraction(number), "number")
    if way < 0.45:
        day = datetime.date(1901, 1, 1) + datetime.timedelta(days=rng.randrange(60_000))
        return Truth(str((day - datetime.date(1899, 12, 30)).days), day.isoformat(), None, "date")
    if way < 0.52:
        flag = rng.choice(["0", "1", "false", "true"])
        return Truth(flag, "TRUE" if flag in ("1", "true") else "FALSE", None, "boolean")
    if way < 0.55:
        return Truth("#DIV/0!", "#DIV/0!", None, "error")
    if way < 0.57:
        return Truth("", "", None, "unsaved")
    return text_cell(rng)


def table_of(rng: random.Random, cell: Any) -> tuple[list[str], list[list[Truth]]]:
    pool = ["name", "a", "b;c", "d,e", "f | g", "B1: x", "h\ni", "數量", "007", "=z"]
    header = rng.sample(pool, rng.randint(2, 5))
    rows = [[cell(rng) for _ in header] for _ in range(rng.randint(1, 8))]
    if rng.random() < 0.3:
        rows.insert(rng.randrange(len(rows) + 1), [Truth("", "") for _ in header])
    return header, rows


def as_csv(header: list[str], rows: list[list[Truth]], separator: str, rng: random.Random) -> str:
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=separator, lineterminator=rng.choice(["\n", "\r\n"]))
    writer.writerow(header)
    for row in rows:
        cells = [cell.raw for cell in row]
        while cells and not cells[-1] and rng.random() < 0.4:
            cells.pop()  # programs leave out empty cells at the end of a row
        writer.writerow(cells)
    return out.getvalue()


STYLES = (f'<styleSheet {S}><numFmts count="1"><numFmt numFmtId="170" formatCode="[$-404]yyyy\\-mm\\-dd;@"/></numFmts>'
          '<cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="170"/></cellXfs></styleSheet>')


def as_xlsx(header: list[str], rows: list[list[Truth]], rng: random.Random) -> bytes:
    words: list[str] = []

    def one(at: str, cell: Truth) -> str:
        if cell.kind == "number":
            return f'<c r="{at}"><v>{cell.raw}</v></c>'
        if cell.kind == "date":
            return f'<c r="{at}" s="{rng.choice("12")}"><v>{cell.raw}</v></c>'
        if cell.kind in ("boolean", "error"):
            return f'<c r="{at}" t="{cell.kind[0]}"><v>{cell.raw}</v></c>'
        if cell.kind == "unsaved":
            return f'<c r="{at}"><f>1+1</f>{rng.choice(["", "<v></v>", "<v/>"])}</c>'
        if not cell.raw:
            return rng.choice(["", f'<c r="{at}"/>'])
        value = cell.raw.replace("_x0041_", "_x005F_x0041_")
        if rng.random() < 0.5:
            return f'<c r="{at}" t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'
        words.append(value)
        return f'<c r="{at}" t="s"><v>{len(words) - 1}</v></c>'

    lines = [[Truth(name, name) for name in header], *rows]
    body = "".join(f'<row r="{number}">{"".join(one(f"{chr(65 + place)}{number}", cell) for place, cell in enumerate(row))}</row>'
                   for number, row in enumerate(lines, start=1))
    shared = "".join(f'<si><t xml:space="preserve">{escape(word)}</t></si>' for word in words)
    rels = "".join(f'<Relationship Id="rId{n}" Type="t" Target="{name}"/>' for n, name in enumerate(
        ("worksheets/sheet1.xml", "sharedStrings.xml", "styles.xml"), start=1))
    return package({
        "xl/workbook.xml": f'<workbook {S} {R}><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{RELS}">{rels}</Relationships>',
        "xl/sharedStrings.xml": f"<sst {S}>{shared}</sst>", "xl/styles.xml": STYLES,
        "xl/worksheets/sheet1.xml": f"<worksheet {S}><sheetData>{body}</sheetData></worksheet>"})


def filled(rows: list[list[Truth]]) -> list[tuple[int, list[Truth]]]:
    return [(number, row) for number, row in enumerate(rows, start=2) if any(cell.shown or cell.kind == "unsaved" for cell in row)]


def check_table(found: Table, header: list[str], rows: list[list[Truth]]) -> None:
    truth = filled(rows)
    assert found.header == tuple(name.strip() for name in header)
    assert found.rows == tuple(tuple(cell.shown for cell in row) for _, row in truth)
    assert found.numbers == tuple(number for number, _ in truth)
    for line, (_, row) in enumerate(truth):
        for place, cell in enumerate(row):
            try:
                assert found.number(line, place) == cell.number, cell
            except ToolRefused as exc:
                assert exc.code == "TABLE_NUMBER_AMBIGUOUS" and cell.raw in OPEN and exc.where == f"{found.at(line, place)} ({cell.raw})"


def check_summary(found: ToolResult, header: list[str], rows: list[list[Truth]]) -> None:
    listed = list(csv.reader(io.StringIO(found.files["frequencies.csv"].decode("utf-8-sig"))))[1:]
    columns = list(csv.DictReader(io.StringIO(found.files["columns.csv"].decode("utf-8-sig"))))
    for place, name in enumerate(header):
        cells = [row[place] for _, row in filled(rows)]
        values = [cell for cell in cells if cell.shown]
        record = columns[place]
        assert (int(record["count"]), int(record["missing"])) == (len(values), len(cells) - len(values))
        if values and all(cell.number is not None for cell in values):
            numbers = [cell.number for cell in values if cell.number is not None]
            assert [Fraction(record["minimum"]), Fraction(record["maximum"])] == [min(numbers), max(numbers)]
            assert float(record["mean"]) == float(sum(numbers) / len(numbers))
        elif values:
            assert record["holds"] == "TEXT"
            own = Counter({unguarded(row[1]): int(row[2]) for row in listed if unguarded(row[0]) == name.strip()})
            assert own == Counter(cell.shown for cell in values)


def unguarded(cell: str) -> str:
    return cell[1:] if cell[:1] == "'" else cell


def summary(*documents: Document, **values: str) -> ToolResult:
    tool = kind("DATA_SUMMARY").tool
    assert tool is not None
    return tool(given("document", *documents, **({"language": "en"} if documents else inputs.clean(
        kind("DATA_SUMMARY"), {"language": "en", **values}))))


def attempt(make: Any, *check: Any) -> str:
    """"" when the truth came out, else the code of the refusal."""
    try:
        found = make()
    except (ToolRefused, inputs.InputRefused) as exc:
        return str(exc.code)
    check[0](found, *check[1:])
    return ""


@pytest.mark.parametrize("way", [",", ";", "\t", "xlsx", "pasted ,", "pasted ;", "pasted \t"])
def test_a_tool_gives_exactly_the_cells_or_refuses(way: str) -> None:
    codes: Counter[str] = Counter()
    for seed in range(250):
        rng = random.Random(f"{way}{seed}")
        header, rows = table_of(rng, sheet_cell if way == "xlsx" else text_cell)
        if way.startswith("pasted"):
            typed = as_csv(header, rows, way[-1], rng)
            chosen = {"separator": SIGNS[way[-1]]}

            def pasted(**more: str) -> Table:
                values = {"language": "en", "table": typed, **more}  # noqa: B023 - called in this round
                return read_table(given(**inputs.clean(kind("DATA_SUMMARY"), values)))

            codes[attempt(pasted, check_table, header, rows)] += 1
            assert attempt(lambda: pasted(**chosen), check_table, header, rows) in ("", "TABLE_TOO_FEW_ROWS", "WORK_INPUT_INVALID")
            attempt(lambda: summary(table=typed), check_summary, header, rows)
        else:
            source = document("t.xlsx", as_xlsx(header, rows, rng)) if way == "xlsx" else document(
                "t.csv", as_csv(header, rows, way, rng))
            codes[attempt(lambda: read_table(given("document", source)), check_table, header, rows)] += 1
            attempt(lambda: summary(source), check_summary, header, rows)
            if way != "xlsx":  # with the separator that a person names nothing is left to guess
                assert attempt(lambda: read_table(given("document", source, separator=SIGNS[way])), check_table, header,
                               rows) in ("", "TABLE_TOO_FEW_ROWS")
    assert codes[""] > 120, codes  # the truth, most of the time; a reader that refuses everything is no reader
    assert set(codes) <= {"", "TABLE_FORMULA_NOT_SAVED", "TABLE_SEPARATOR_NOT_CERTAIN", "TABLE_TOO_FEW_ROWS",
                          "WORK_INPUT_INVALID"}  # the last: a pasted text with an invisible sign


@pytest.mark.parametrize("separator", [",", ";", "\t"])
def test_a_table_as_an_excel_file_holds_the_same_cells(separator: str) -> None:
    tool, made = kind("TABLE_TO_EXCEL").tool, 0
    assert tool is not None
    for seed in range(120):
        rng = random.Random(f"excel{separator}{seed}")
        header, rows = table_of(rng, text_cell)
        source = document("t.csv", as_csv(header, rows, separator, rng))
        try:
            data = tool(given("document", source)).files["table.xlsx"]
        except ToolRefused as exc:
            assert exc.code == "TABLE_SEPARATOR_NOT_CERTAIN"
            continue
        made += 1
        cells = {cell["at"]: cell for cell in read_office(data, XLSX)["sheets"][0]["cells"]}
        truth = {f"{chr(65 + place)}{number}": cell for number, row in enumerate(rows, start=2) for place, cell in enumerate(row)
                 if cell.raw}
        assert set(cells) == set(truth) | {f"{chr(65 + place)}1" for place in range(len(header))}
        for at, cell in truth.items():
            value = str(cells[at]["value"]).replace("_x005F_", "_")
            assert value == cell.raw if cells[at]["type"] == "text" else Fraction(value) == cell.number
    assert made > 80
