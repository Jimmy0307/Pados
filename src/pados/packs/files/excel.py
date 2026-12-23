# SPDX-License-Identifier: AGPL-3.0-only
"""Rows to an Excel workbook. A cell is a number or a text; no cell is ever a formula."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from pados.packs.files.package import OFFICE, Part, write
from pados.work_kinds.cells import NUMBER, Cell, Marks, ambiguous, value_of
from pados.work_kinds.tables import column_letters
from pados.work_kinds.writing import starts_formula, xml_text

ROWS_MAX, COLUMNS_MAX, CELL_CHARS_MAX, SHEETS_MAX = 1_048_576, 16_384, 32_767, 50
_S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_NOT_IN_NAME = re.compile(r"[\[\]:*?/\\\x00-\x1f]")
_ESCAPE = re.compile(r"_(?=x[0-9A-Fa-f]{4}_)")  # Excel would read ``_x0041_`` as the letter A
_PLAIN, _HEADER, _QUOTED = 0, 1, 2
_DIGITS = 15  # Excel keeps no more


@dataclass(frozen=True)
class Sheet:
    name: str
    rows: tuple[tuple[Cell, ...], ...]
    marks: Marks = Marks(thousands=False, decimal_comma=False)


def as_number(cell: Cell, marks: Marks) -> str | None:
    """The cell as Excel's number, only when nothing is lost: ``007``, ``+3``, ``1.10``, ``1E5``, a lone ``1,234`` that could
    mean two numbers, and long digit strings stay text."""
    text = cell.text.replace(",", "")
    if value_of(cell) is None or ambiguous(cell, marks):
        return None
    if cell.kind != NUMBER and (text[0] in "+." or "e" in text.lower() or "." in text and text.endswith("0")):
        return None
    return None if len(re.sub(r"[eE].*|[.-]", "", text).strip("0")) > _DIGITS else text


def sheet_names(names: Sequence[str]) -> list[str]:
    """Names Excel accepts: at most 31 characters, none twice (upper and lower case are the same)."""
    found: list[str] = []
    for number, name in enumerate(names, start=1):
        base = _NOT_IN_NAME.sub(" ", name).strip(" '") or f"Sheet{number}"
        base = f"Sheet {base}" if base.lower() == "history" else base
        shown, extra = base[:31], 1
        while shown.lower() in {item.lower() for item in found}:
            extra += 1
            shown = f"{base[:31 - len(str(extra)) - 3]} ({extra})"
        found.append(shown)
    return found


def _would_change(text: str) -> bool:
    """Excel could read it as a formula, a number or a date if a person opened the cell and pressed Enter."""
    return starts_formula(text) or text[0] in "'.+-0123456789"


def _cell(row: int, column: int, cell: Cell, marks: Marks) -> str:
    value = cell.text
    if not value:
        return ""
    at = f"{column_letters(column)}{row}"
    if row > 1 and (number := as_number(cell, marks)) is not None:
        return f'<c r="{at}"><v>{number}</v></c>'
    # The quote mark of the style keeps it text also when a person edits the cell.
    style = _HEADER if row == 1 else _QUOTED if _would_change(value) else _PLAIN
    return f'<c r="{at}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{xml_text(_ESCAPE.sub("_x005F_", value))}</t></is></c>'


def _width(cells: Sequence[str]) -> int:
    widest = max((sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in line) for cell in cells[:500]
                  for line in cell.split("\n")), default=0)
    return min(max(widest + 2, 8), 60)


def _sheet(sheet: Sheet) -> str:
    columns = max(map(len, sheet.rows))
    words = [[cell.text for cell in row] for row in sheet.rows]
    rows = "".join(f'<row r="{number}">{"".join(_cell(number, place, cell, sheet.marks) for place, cell in enumerate(row, start=1))}</row>'
                   for number, row in enumerate(sheet.rows, start=1))
    widths = "".join(f'<col min="{place + 1}" max="{place + 1}" customWidth="1" '
                     f'width="{_width([row[place] for row in words if place < len(row)])}"/>' for place in range(columns))
    return (f'<worksheet {_S}><dimension ref="A1:{column_letters(columns)}{len(sheet.rows)}"/><sheetViews><sheetView '
            'workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView>'
            f'</sheetViews><cols>{widths}</cols><sheetData>{rows}</sheetData></worksheet>')


_STYLES = (f'<styleSheet {_S}><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/>'
           '<name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill>'
           '<patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFEDEDED"/>'
           '</patternFill></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border>'
           '</borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
           '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
           '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" quotePrefix="1" applyFont="1" applyFill="1"/>'
           '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" quotePrefix="1"/></cellXfs>'
           '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def xlsx(title: str, sheets: Sequence[Sheet]) -> bytes:
    names = sheet_names([sheet.name for sheet in sheets])
    listed = "".join(f'<sheet name="{xml_text(name)}" sheetId="{number}" r:id="rId{number}"/>'
                     for number, name in enumerate(names, start=1))
    kind = "spreadsheetml."
    parts = [Part("xl/workbook.xml", f"{kind}sheet.main", f'<workbook {_S} xmlns:r="{OFFICE}/relationships"><sheets>{listed}'
                  "</sheets></workbook>"),
             *(Part(f"xl/worksheets/sheet{number}.xml", f"{kind}worksheet", _sheet(sheet))
               for number, sheet in enumerate(sheets, start=1)),
             Part("xl/styles.xml", f"{kind}styles", _STYLES)]
    return write(title, "xl/workbook.xml", parts, {"xl/workbook.xml": [
        *(("worksheet", f"worksheets/sheet{number}.xml") for number in range(1, len(sheets) + 1)), ("styles", "styles.xml")]})
