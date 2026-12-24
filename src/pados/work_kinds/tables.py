# SPDX-License-Identifier: AGPL-3.0-only
"""Tables for tools: from an imported Excel or CSV document, or from text pasted into the form.

A document gives the cells that its import stored (``cells``), each with its row, column and type; the text of a passage is
never taken apart. A document without them, or a pasted text that can be split in two ways, is refused.
"""
from __future__ import annotations

import csv
import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from pados.work_kinds.cells import (
    TEXT,
    UNSAVED,
    Area,
    Cell,
    Marks,
    ambiguous,
    checked_cells,
    checked_merged,
    checked_text,
    marks_of,
    separated,
    separator_of,
    value_of,
)
from pados.work_kinds.contract import Choice, Document, FieldKind, InputField, Label, ToolInput, ToolRefused

TYPED_MAX_CHARS = 15_000
CELLS_MAX = 200_000
WIDE_MAX = 5_000_000  # cells, empty ones included, of a document with few cells far apart
SHEETS = ("Excel", "CSV")
_NUMBER_RULE = {
    "zh": "數字以點作為小數點；逗號只在每三位數之間視為千分位。0,125 與 007 視為文字。{lone}",
    "en": "A point is the decimal sign; a comma counts only between groups of three digits. 0,125 and 007 are text. {lone}"}
_LONE = {
    ("zh", True): "本表中單獨的 1,234 讀作一千二百三十四。", ("zh", False): "單獨的 1,234 在本表中有兩種讀法，若用於計算會停止並指出儲存格。",
    ("en", True): "In this table a lone 1,234 is read as one thousand two hundred and thirty-four.",
    ("en", False): "In this table a lone 1,234 can be read in two ways; a calculation that needs it stops and names the cell."}
_POINT_OPEN = {"zh": "單獨的 1.234 也是如此。", "en": " The same holds for a lone 1.234."}

_SIGNS = {"COMMA": ",", "SEMICOLON": ";", "TAB": "\t"}
SEPARATOR = InputField(
    "separator", FieldKind.CHOICE, Label("儲存格的分隔符號", "What separates the cells"), 1,
    Label("選填，只用於 CSV 與貼上的表格。留空時由內容判斷；無法確定時會請您選擇。",
          "Optional, for a CSV file or a pasted table. When it is empty it is found in the text, and you are asked when that is "
          "not certain."), required=False,
    choices=(Choice("COMMA", Label("逗號 ,", "Comma ,")), Choice("SEMICOLON", Label("分號 ;", "Semicolon ;")),
             Choice("TAB", Label("Tab", "Tab"))))
TABLE_INPUTS = (
    InputField("document", FieldKind.DOCUMENTS, Label("表格文件（Excel 或 CSV）", "Table document (Excel or CSV)"), 1,
               Label("請選一份已匯入的文件，或在下方貼上表格，兩者擇一。",
                     "Choose one imported document, or paste the table below. Not both."), required=False, formats=SHEETS, exact=SHEETS),
    InputField("sheet", FieldKind.TEXT, Label("工作表名稱", "Name of the sheet"), 100,
               Label("只有在文件含多個工作表時才需要。", "Only needed when the document has more than one sheet."),
               required=False),
    InputField("table", FieldKind.TEXT, Label("或貼上表格", "Or paste the table"), TYPED_MAX_CHARS,
               Label("可直接從 Excel 複製貼上，或每行一列並以逗號分隔。第一列是欄位名稱。",
                     "Copy it from Excel, or write one row on each line with commas. The first row holds the column names."),
               required=False),
    SEPARATOR,
)


@dataclass(frozen=True)
class SheetRow:
    sheet: str
    number: int  # as a person counts the rows of the file, empty ones included
    cells: tuple[Cell, ...]  # from the first column to the last with content
    merged: tuple[Area, ...] = ()  # merged areas of the sheet that the import stored with this row

    @property
    def texts(self) -> tuple[str, ...]:
        return tuple(cell.text for cell in self.cells)


@dataclass(frozen=True)
class Table:
    header: tuple[str, ...]
    cells: tuple[tuple[Cell, ...], ...]  # every row as wide as the header; an empty cell has the text ""
    numbers: tuple[int, ...]  # the row number of every row, as a person counts it
    positions: tuple[int, ...]  # the column number of every column in the original
    source: Mapping[str, Any]  # where it came from, with a digest
    marks: Marks

    @property
    def rows(self) -> tuple[tuple[str, ...], ...]:
        return tuple(tuple(cell.text for cell in row) for row in self.cells)

    def at(self, row: int, column: int) -> str:
        """The name of a cell in the original, for example ``B7``."""
        return f"{column_letters(self.positions[column])}{self.numbers[row]}"

    def number(self, row: int, column: int) -> Fraction | None:
        """The exact number in a cell, or None. Refuses a cell that could be two different numbers."""
        cell = self.cells[row][column]
        if ambiguous(cell, self.marks):
            raise ToolRefused("TABLE_NUMBER_AMBIGUOUS", f"{self.at(row, column)} ({cell.text})")
        return value_of(cell)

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


def number_rule(marks: Marks, language: str) -> str:
    """How numbers were read, for every report."""
    return _NUMBER_RULE[language].format(lone=_LONE[language, marks.thousands]) + (_POINT_OPEN[language] if marks.open_point else "")


# --- what the import stored -------------------------------------------------------------------------------------------
def read_document(document: Document, chosen: str = "") -> tuple[list[SheetRow], str]:
    """The rows with content, and the sign between the cells of a CSV file ("" for a workbook). ``chosen``: the value of the
    input ``separator``, which decides for a CSV file."""
    try:
        if document.format == "CSV":
            return _csv_rows([checked_text(item.source) for item in document.passages], chosen)
        return _sheet_rows(document), ""
    except ToolRefused:
        raise
    except ValueError:
        raise ToolRefused("WORK_DOCUMENT_IMPORT_AGAIN", document.title[:80]) from None


def _csv_rows(parts: Sequence[tuple[str, str, bool]], chosen: str) -> tuple[list[SheetRow], str]:
    if not parts:
        return [], ","
    _, found, certain = parts[0]
    rows, separator = _split("".join(lines for lines, _, _ in parts), chosen, found, certain)
    return [SheetRow("", row.number, row.cells[:max(place for place, text in enumerate(row.texts, start=1) if text)])
            for row in rows if any(text.strip() for text in row.texts)], separator


def _split(text: str, chosen: str, found: str, certain: bool) -> tuple[list[SheetRow], str]:
    if not chosen and not certain:
        raise ToolRefused("TABLE_SEPARATOR_NOT_CERTAIN")
    separator = _SIGNS[chosen] if chosen else found
    try:
        rows = separated(text, separator)
    except csv.Error:
        raise ToolRefused("TABLE_NOT_READABLE") from None
    if sum(map(len, rows)) > WIDE_MAX:
        raise ToolRefused("TABLE_TOO_LARGE")
    return [SheetRow("", number, tuple(map(Cell, row))) for number, row in enumerate(rows, start=1)], separator


def _sheet_rows(document: Document) -> list[SheetRow]:
    rows: list[SheetRow] = []
    wide = 0
    for item in document.passages:
        merged = checked_merged(item.source)
        for number, cells in checked_cells(item.source):
            if unsaved := next((column for column, cell in cells if cell.kind == UNSAVED), 0):
                raise ToolRefused("TABLE_FORMULA_NOT_SAVED", f"{column_letters(unsaved)}{number}")
            wide += cells[-1][0] if cells else 0
            if wide > WIDE_MAX:
                raise ToolRefused("TABLE_TOO_LARGE")
            places = dict(cells)
            rows.append(SheetRow(str(item.anchor.get("sheet") or ""), number, tuple(
                places.get(column, Cell("")) for column in range(1, max(places, default=0) + 1)), merged))
            merged = ()
    return rows


# --- merged cells -----------------------------------------------------------------------------------------------------
def title_rows(rows: Sequence[SheetRow]) -> tuple[int, ...]:
    """The numbers of the leading rows that hold nothing but a title merged across columns. Any other merged area that
    reaches the table is refused: which of its rows and columns the one value belongs to can not be said."""
    areas = sorted(area for row in rows for area in row.merged)
    filled = [row for row in rows if any(text.strip() for text in row.texts)]
    if not areas or not filled:
        return ()
    wide = {area[:2] for area in areas if area[3] > area[1]}
    titles = next((place for place, row in enumerate(filled) if not _is_title(row, wide)), len(filled))
    if titles < len(filled) and not _names_columns(filled[titles]):
        titles = 0  # "Team" merged above "a | 1" is a heading, not a title
    table = [(row.number, _filled(row)) for row in filled[titles:]]
    if table:
        left, right = min(places[0] for _, places in table), max(places[-1] for _, places in table)
        for top, first, bottom, last in areas:
            if top <= table[-1][0] and bottom >= table[0][0] and first <= right and last >= left:
                raise ToolRefused("TABLE_CELLS_MERGED", f"{column_letters(first)}{top}:{column_letters(last)}{bottom}")
    return tuple(row.number for row in filled[:titles])


def _filled(row: SheetRow) -> list[int]:
    return [place for place, text in enumerate(row.texts, start=1) if text.strip()]


def _is_title(row: SheetRow, wide: Collection[tuple[int, ...]]) -> bool:
    places = _filled(row)
    return len(places) == 1 and (row.number, places[0]) in wide


def _names_columns(row: SheetRow) -> bool:
    """Words, or whole numbers that are years."""
    cells = [Cell(cell.text.strip(), cell.kind) for cell in row.cells if cell.text.strip()]
    values = [value_of(cell) for cell in cells]
    return all(cell.kind == TEXT if value is None else value.denominator == 1 and 1900 <= value <= 2100
               for cell, value in zip(cells, values, strict=True)) and None in values


# --- one table for a tool ---------------------------------------------------------------------------------------------
def check_table(values: Mapping[str, Any], *, corner: bool = False) -> Table | None:
    """For ``WorkKind.check``: exactly one table is given, and a pasted one can be read. None for a document."""
    typed, chosen = str(values.get("table") or ""), values.get("document")
    if typed and chosen:
        raise ToolRefused("TABLE_GIVEN_TWICE")
    if not typed and not chosen:
        raise ToolRefused("TABLE_MISSING")
    return _typed(typed, str(values.get("separator") or ""), corner) if typed else None


def read_table(given: ToolInput, *, corner: bool = False) -> Table:
    """The table of the three fields ``TABLE_INPUTS``. ``corner``: the first column holds row names and the cell above
    them may be empty or left out, as in a matrix."""
    documents = given.documents.get("document", ())
    typed = check_table({**given.values, "document": documents}, corner=corner)
    return typed if typed is not None else _from_document(documents[0], given.values, corner)


def typed_rows(text: str, chosen: str = "") -> tuple[list[SheetRow], str]:
    """The cells of a pasted table, and the sign between them: a tab (as copied from a spreadsheet), comma or semicolon."""
    return _split(text, chosen, *separator_of(text))


def _typed(text: str, chosen: str, corner: bool) -> Table:
    rows, separator = typed_rows(text, chosen)
    return _table(rows, separator, {"kind": "typed", "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                                    **separator_record(separator, chosen)}, corner)


def separator_record(separator: str, chosen: str) -> dict[str, Any]:
    """What separated the cells and who said so, for a report, a result or the evidence. Empty for a workbook."""
    return {"separator": separator, "separator_chosen": bool(chosen)} if separator else {}


def sheets_of(rows: Sequence[SheetRow]) -> dict[str, list[SheetRow]]:
    sheets: dict[str, list[SheetRow]] = {}
    for row in rows:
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


def _from_document(document: Document, values: Mapping[str, Any], corner: bool) -> Table:
    chosen = str(values.get("separator") or "")
    rows, separator = read_document(document, chosen)
    sheets = sheets_of(rows)
    name = chosen_sheet(sheets, str(values.get("sheet") or ""))
    source = {"kind": "document", "title": document.title, "version": document.version, "file_name": document.file_name,
              "format": document.format, "sha256": document.sha256, "sheet": name,
              "warnings": list(document.warnings), **separator_record(separator, chosen)}
    return _table(sheets[name], separator, source, corner)


def _table(raw: Sequence[SheetRow], separator: str, source: Mapping[str, Any], corner: bool) -> Table:
    titles = title_rows(raw)
    lines = [(row.number, cells) for row in raw if row.number not in titles and (cells := _trimmed(row.cells))]
    if len(lines) < 2:
        raise ToolRefused("TABLE_TOO_FEW_ROWS")
    top, *body = lines
    header = tuple(cell.text for cell in top[1])
    if corner and all(len(cells) == len(header) + 1 for _, cells in body):
        header = ("", *header)
    if wide := next((number for number, cells in body if len(cells) > len(header)), 0):
        raise ToolRefused("TABLE_ROW_LENGTH", str(wide))
    if titles:
        source = {**source, "title_rows": list(titles), "header_row": top[0]}
    if len(header) * len(body) > CELLS_MAX:
        raise ToolRefused("TABLE_TOO_LARGE")
    rows = [(*cells, *[Cell("")] * (len(header) - len(cells))) for _, cells in body]
    kept = [index for index, name in enumerate(header) if name or any(row[index].text for row in rows)]
    names = [header[index] for index in kept]
    for place, name in enumerate(names):
        where = f"{column_letters(kept[place] + 1)}{top[0]}"
        if not name and place:
            raise ToolRefused("TABLE_HEADER_EMPTY", where)
        if name in names[:place]:
            raise ToolRefused("TABLE_HEADER_REPEATED", where)
    return Table(tuple(names), tuple(tuple(row[index] for index in kept) for row in rows),
                 tuple(number for number, _ in body), tuple(index + 1 for index in kept), source,
                 marks_of((cell for row in rows for cell in row), separator))


def _trimmed(cells: Sequence[Cell]) -> tuple[Cell, ...]:
    """Cells without outer spaces, and without the empty cells at the end of the row."""
    clean = [Cell(cell.text.strip(), cell.kind) for cell in cells]
    while clean and not clean[-1].text:
        clean.pop()
    return tuple(clean)
