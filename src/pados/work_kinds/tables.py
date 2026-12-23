# SPDX-License-Identifier: AGPL-3.0-only
"""Tables for tools: from an imported Excel or CSV document, or from text pasted into the form.

The import keeps text, not the file. It writes a sheet row as ``A7: value | B7: value`` and a CSV row as
``name: value | ...``, with white space collapsed (``project_knowledge.publishing.normalized``), so nothing but the
separator stays of an empty cell. ``rows_of`` turns that back into cells. A row that can be read in more than one way is marked
``certain = False``. ``read_table`` refuses such a row, because a calculation must not run on a guess.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from pados.work_kinds.contract import Document, FieldKind, InputField, Label, ToolInput, ToolRefused

TYPED_MAX_CHARS = 15_000
CELLS_MAX = 200_000
SHEETS = ("Excel", "CSV")
_SHEET_ROW = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6}):(?:\s|$)")
_SEPARATOR = re.compile(r"(?<= )\|(?= )")
_NO_VALUE = "(formula without a saved value)"
_COLUMNS_MAX = 16_384
_NUMBER = re.compile(r"[+-]?(?:[0-9]{1,16}|[0-9]{1,3}(?:,[0-9]{3}){1,4})?(?:\.[0-9]{1,20})?(?:[eE][+-]?[0-9]{1,2})?")
_NUMBER_MAX = 10**15

TABLE_INPUTS = (
    InputField("document", FieldKind.DOCUMENTS, Label("表格文件（Excel 或 CSV）", "Table document (Excel or CSV)"), 1,
               Label("請選一份已匯入的文件，或在下方貼上表格，兩者擇一。",
                     "Choose one imported document, or paste the table below. Not both."), required=False, formats=SHEETS),
    InputField("sheet", FieldKind.TEXT, Label("工作表名稱", "Name of the sheet"), 100,
               Label("只有在文件含多個工作表時才需要。", "Only needed when the document has more than one sheet."),
               required=False),
    InputField("table", FieldKind.TEXT, Label("或貼上表格", "Or paste the table"), TYPED_MAX_CHARS,
               Label("可直接從 Excel 複製貼上，或每行一列並以逗號分隔。第一列是欄位名稱。",
                     "Copy it from Excel, or write one row on each line with commas. The first row holds the column names."),
               required=False),
)


@dataclass(frozen=True)
class SheetRow:
    sheet: str
    cells: tuple[str, ...]
    certain: bool = True
    number: int = 0  # the row in the sheet; 0 when the import does not say


@dataclass(frozen=True)
class Table:
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]  # every row as wide as the header; an empty cell is ""
    numbers: tuple[int, ...]  # the row number of every row, as a person counts it
    positions: tuple[int, ...]  # the column number of every column in the original
    source: Mapping[str, Any]  # where it came from, with a digest

    def at(self, row: int, column: int) -> str:
        """The name of a cell in the original, for example ``B7``."""
        return f"{column_letters(self.positions[column])}{self.numbers[row]}"

    def column(self, name: str) -> int:
        if name not in self.header:
            raise ToolRefused("TABLE_COLUMN_NOT_FOUND", name[:80])
        return self.header.index(name)


def column_letters(number: int) -> str:
    """1 -> A, 26 -> Z, 27 -> AA."""
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def number_of(cell: str) -> Fraction | None:
    """The exact decimal in a cell, or None. A comma is only accepted between groups of three digits."""
    if not any(character.isdigit() for character in cell) or not _NUMBER.fullmatch(cell):
        return None
    if cell.lstrip("+-")[:1] in {"e", "E"}:
        return None
    value = Fraction(cell.replace(",", ""))
    return value if abs(value) <= _NUMBER_MAX else None


# --- what the import wrote --------------------------------------------------------------------------------------------
def _column(name: str) -> int:
    value = 0
    for letter in name:
        value = value * 26 + ord(letter) - 64
    return value


def _sheet_lines(text: str) -> Iterator[str]:
    """One item for each row; a line that does not start a row belongs to the cell before it."""
    current: str | None = None
    for line in text.split("\n"):
        if _SHEET_ROW.match(line):
            if current is not None:
                yield current
            current = line
        else:
            current = line if current is None else f"{current}\n{line}"
    if current is not None:
        yield current


def _sheet_row(sheet: str, line: str) -> SheetRow:
    start = _SHEET_ROW.match(line)
    if start is None:
        return SheetRow(sheet, (line,), certain=False)
    parts = re.split(rf" \| (?=[A-Z]{{1,3}}{start[2]}:(?:\s|$))", line)
    cells: dict[int, str] = {}
    for part in parts:
        name, _, value = part.partition(":")
        cells[_column(name.removesuffix(start[2]))] = value.strip()
    order = [_column(part.partition(":")[0].removesuffix(start[2])) for part in parts]
    width = max(order)
    if width > _COLUMNS_MAX:
        return SheetRow(sheet, (line,), False, int(start[2]))
    certain = order == sorted(set(order)) and _NO_VALUE not in cells.values()
    return SheetRow(sheet, tuple(cells.get(number, "") for number in range(1, width + 1)), certain,
                    int(start[2]))


def _plain_cells(line: str) -> tuple[str, ...]:
    """The cells of a row without names; two separators next to each other share one space."""
    return tuple(cell.strip() for cell in _SEPARATOR.split(f" {line} "))


def _csv_rows(text: str) -> Iterator[SheetRow]:
    lines = text.split("\n")
    header = _plain_cells(lines[0])
    first, records = f"{header[0]}:", [lines[0]]
    for line in lines[1:]:
        # With named cells every record starts with the first name; any other line continues the record before it.
        if line.startswith(first) or not any(item.startswith(first) for item in lines[1:]):
            records.append(line)
        else:
            records[-1] += f"\n{line}"
    named = re.compile(r" \| ".join(rf"{re.escape(name)}:(?:\s(.*?))?" for name in header), re.DOTALL)
    yield SheetRow("", header)
    for record in records[1:]:
        match = named.fullmatch(record)
        cells = tuple((cell or "").strip() for cell in match.groups()) if match else _plain_cells(record)
        # A row of another length has no names, so it looks like more lines of the last cell.
        doubtful = any(f" | {name}:" in cell for cell in cells for name in header[1:]) or any(
            "\n" in cell and _SEPARATOR.search(cell) for cell in cells)
        yield SheetRow("", cells, len(cells) == len(header) and not doubtful)


def rows_of(document: Document) -> list[SheetRow]:
    if document.format != "Excel":
        return list(_csv_rows("\n".join(item.text for item in document.passages)))
    return [_sheet_row(str(item.anchor.get("sheet") or ""), line)
            for item in document.passages for line in _sheet_lines(item.text)]


# --- one table for a tool ---------------------------------------------------------------------------------------------
def check_table(values: Mapping[str, Any], *, corner: bool = False) -> Table | None:
    """For ``WorkKind.check``: exactly one table is given, and a pasted one can be read. None for a document."""
    typed, chosen = str(values.get("table") or ""), values.get("document")
    if typed and chosen:
        raise ToolRefused("TABLE_GIVEN_TWICE")
    if not typed and not chosen:
        raise ToolRefused("TABLE_MISSING")
    return _typed(typed, corner) if typed else None


def read_table(given: ToolInput, *, corner: bool = False) -> Table:
    """The table of the three fields ``TABLE_INPUTS``. ``corner``: the first column holds row names and the cell above
    them may be empty or left out, as in a matrix."""
    documents = given.documents.get("document", ())
    typed = check_table({**given.values, "document": documents}, corner=corner)
    return typed if typed is not None else _from_document(documents[0], str(given.values.get("sheet") or ""), corner)


def typed_rows(text: str) -> list[tuple[str, ...]]:
    """The cells of a pasted table: tabs (as copied from a spreadsheet), commas or semicolons."""
    first = text.partition("\n")[0]
    delimiter = "\t" if "\t" in first else max((",", ";"), key=first.count)
    try:
        return [tuple(row) for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)]
    except csv.Error:
        raise ToolRefused("TABLE_NOT_READABLE") from None


def _typed(text: str, corner: bool) -> Table:
    source = {"kind": "typed", "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    return _table([(number, row) for number, row in enumerate(typed_rows(text), start=1)], source, corner)


def sheets_of(document: Document) -> dict[str, list[SheetRow]]:
    sheets: dict[str, list[SheetRow]] = {}
    for row in rows_of(document):
        sheets.setdefault(row.sheet, []).append(row)
    return sheets


def chosen_sheet(sheets: Mapping[str, list[SheetRow]], sheet: str) -> str:
    if not sheets:
        raise ToolRefused("WORK_DOCUMENT_HAS_NO_TABLE")
    if sheet and sheet not in sheets:
        raise ToolRefused("TABLE_SHEET_NOT_FOUND", sheet)
    if not sheet and len(sheets) > 1:
        raise ToolRefused("TABLE_SHEET_NOT_CHOSEN")
    return sheet or next(iter(sheets))


def _from_document(document: Document, sheet: str, corner: bool) -> Table:
    sheets = sheets_of(document)
    name = chosen_sheet(sheets, sheet)
    rows = [(row.number or number, row) for number, row in enumerate(sheets[name], start=1)]
    if doubtful := next((number for number, row in rows if not row.certain), 0):
        raise ToolRefused("TABLE_ROW_NOT_CERTAIN", str(doubtful))
    source = {"kind": "document", "title": document.title, "version": document.version, "file_name": document.file_name,
              "format": document.format, "sha256": document.sha256, "sheet": name}
    return _table([(number, row.cells) for number, row in rows], source, corner)


def _table(raw: Sequence[tuple[int, Sequence[str]]], source: Mapping[str, Any], corner: bool) -> Table:
    lines = [(number, _trimmed(cells)) for number, cells in raw]
    lines = [(number, cells) for number, cells in lines if cells]
    if len(lines) < 2:
        raise ToolRefused("TABLE_TOO_FEW_ROWS")
    top, *body = lines
    header = top[1]
    if corner and all(len(cells) == len(header) + 1 for _, cells in body):
        header = ("", *header)
    if wide := next((number for number, cells in body if len(cells) > len(header)), 0):
        raise ToolRefused("TABLE_ROW_LENGTH", str(wide))
    if len(header) * len(body) > CELLS_MAX:
        raise ToolRefused("TABLE_TOO_LARGE")
    rows = [(*cells, *[""] * (len(header) - len(cells))) for _, cells in body]
    kept = [index for index, name in enumerate(header) if name or any(row[index] for row in rows)]
    names = [header[index] for index in kept]
    for place, name in enumerate(names):
        where = f"{column_letters(kept[place] + 1)}{top[0]}"
        if not name and place:
            raise ToolRefused("TABLE_HEADER_EMPTY", where)
        if name in names[:place]:
            raise ToolRefused("TABLE_HEADER_REPEATED", where)
    return Table(tuple(names), tuple(tuple(row[index] for index in kept) for row in rows),
                 tuple(number for number, _ in body), tuple(index + 1 for index in kept), source)


def _trimmed(cells: Sequence[str]) -> tuple[str, ...]:
    """Cells without outer spaces, and without the empty cells at the end of the row."""
    clean = [cell.strip() for cell in cells]
    while clean and not clean[-1]:
        clean.pop()
    return tuple(clean)
