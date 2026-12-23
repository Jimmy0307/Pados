# SPDX-License-Identifier: AGPL-3.0-only
"""One cell as it is in the file, and the rule that says when it is a number. Standard library only.

The import stores the cells of a sheet or CSV next to the text made for search (``cells_source``), because that text can
not be turned back into cells without a guess. ``checked_cells`` reads that record back and refuses any other shape.

The number rule: digits with a decimal point. A comma counts only between groups of three digits. ``1,234`` alone is one
thousand in some countries and one and a quarter in others: it is a number only when commas separate the cells of the file, or when
another cell (``1,234,567`` or ``1,234.5``) settles it. ``007`` is a code, ``0,125`` is text.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, NamedTuple

TEXT, NUMBER, BOOLEAN, ERROR, DATE, UNSAVED = "tnbedf"  # UNSAVED: a formula without a saved value
SEPARATORS = (",", ";", "\t")
COLUMNS_MAX = 16_384
NUMBER_MAX = 10**15
_WHOLE = r"(?:0|[1-9][0-9]{0,15}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,4})"
_NUMBER = re.compile(rf"[+-]?(?=[0-9.])(?:{_WHOLE})?(?:\.[0-9]{{1,20}})?(?:[eE][+-]?[0-9]{{1,2}})?")
_STORED = re.compile(r"[+-]?(?=\.?[0-9])[0-9]{0,40}(?:\.[0-9]{0,40})?(?:[eE][+-]?[0-9]{1,3})?")  # as a workbook stores it
_LONE_GROUP = re.compile(r"[+-]?[1-9][0-9]{0,2},[0-9]{3}")
_LONE_POINT = re.compile(r"[+-]?[1-9][0-9]{0,2}\.[0-9]{3}")
_DECIMAL_COMMA = re.compile(r"[+-]?(?:[0-9]{1,16}|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]+(?:[eE][+-]?[0-9]{1,2})?")
_SETTLED_GROUPS = re.compile(r"[+-]?[1-9][0-9]{0,2}(?:(?:,[0-9]{3}){2,}|(?:,[0-9]{3})+\.[0-9]+)")


class Cell(NamedTuple):
    text: str
    kind: str = TEXT


@dataclass(frozen=True)
class Marks:
    """What the commas and points of one table mean. ``thousands``: a lone ``1,234`` is one thousand."""

    thousands: bool
    decimal_comma: bool


# --- numbers ----------------------------------------------------------------------------------------------------------
def number_of(text: str) -> Fraction | None:
    """The exact decimal that a text is, or None. ``1,234`` is read as thousands; see ``ambiguous``."""
    if not _NUMBER.fullmatch(text) or not any(ch.isdigit() for ch in text.partition("e")[0].partition("E")[0]):
        return None
    value = Fraction(text.replace(",", ""))
    return value if abs(value) <= NUMBER_MAX else None


def value_of(cell: Cell) -> Fraction | None:
    """The number in a cell. A date, TRUE, FALSE and an error are none."""
    if cell.kind == TEXT:
        return number_of(cell.text)
    if cell.kind != NUMBER or not _STORED.fullmatch(cell.text):
        return None
    value = Fraction(cell.text)
    return value if abs(value) <= NUMBER_MAX else None


def _decimal_comma(text: str) -> bool:
    return bool(_DECIMAL_COMMA.fullmatch(text)) and not _LONE_GROUP.fullmatch(text)


def marks_of(cells: Iterable[Cell], separator: str) -> Marks:
    texts = [cell.text for cell in cells if cell.kind == TEXT and ("," in cell.text or "." in cell.text)]
    decimal = any(map(_decimal_comma, texts))
    settled = separator == "," or any(_SETTLED_GROUPS.fullmatch(text) for text in texts)
    return Marks(settled and not decimal, decimal)


def ambiguous(cell: Cell, marks: Marks) -> bool:
    return cell.kind == TEXT and bool(not marks.thousands and _LONE_GROUP.fullmatch(cell.text)
                                      or marks.decimal_comma and _LONE_POINT.fullmatch(cell.text))


def looks_numeric(cell: Cell) -> str:
    """Why a text that a person would call a number is not read as one: a short code, or ""."""
    if value_of(cell) is not None or not any(ch.isdigit() for ch in cell.text):
        return ""
    text = cell.text
    if cell.kind == NUMBER or cell.kind == TEXT and re.fullmatch(r"[+-]?[1-9][0-9]{15,}", text):
        return "LARGE"
    if cell.kind != TEXT:
        return ""
    if _decimal_comma(text):
        return "COMMA"
    if re.fullmatch(r"[+-]?0[0-9]+(?:\.[0-9]+)?", text):
        return "ZERO"
    return "WIDE" if not text.isascii() and number_of(unicodedata.normalize("NFKC", text)) is not None else ""


# --- separated text ---------------------------------------------------------------------------------------------------
def _outside_quotes(text: str) -> str:
    """The text without its quoted cells: a quotation mark opens one only where a cell can start."""
    if '"' not in text:
        return text
    kept, start, size = [], 0, len(text)
    while (opening := text.find('"', start)) >= 0:
        kept.append(text[start:opening])
        if opening and text[opening - 1] not in ",;\t\r\n":
            kept.append('"')
            start = opening + 1
            continue
        end = opening + 1
        while (end := text.find('"', end)) >= 0 and text[end + 1:end + 2] == '"':
            end += 2
        start = size if end < 0 else end + 1
    return "".join([*kept, text[start:]])


def separator_of(text: str) -> tuple[str, bool]:
    """What separates the cells, and whether that is certain.

    A sign counts when it is in the first row outside quotation marks. When several are, the one that gives every row
    the same number of cells is taken, or the only one with which the quotation marks close; when that does not settle it, the most frequent one is returned as not certain.
    """
    lines = [line for line in _outside_quotes(text).splitlines() if line.strip()]
    found = [sign for sign in SEPARATORS if lines and sign in lines[0]]
    if len(found) < 2:
        return (found[0] if found else ","), True
    found = [sign for sign in found if _splits(text, sign)] or found
    if len(found) == 1:
        return found[0], True
    even = [sign for sign in found if len({line.count(sign) for line in lines}) == 1]
    if len(even) == 1:
        return even[0], True
    return max(found, key=lines[0].count), False


def _splits(text: str, separator: str) -> bool:
    try:
        return bool(separated(text, separator))
    except csv.Error:
        return False


def separated(text: str, separator: str) -> list[list[str]]:
    """Raises ``csv.Error`` when a quotation mark is not closed."""
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=separator, strict=True))


# --- the record of the import -----------------------------------------------------------------------------------------
Row = tuple[int, tuple[tuple[int, Cell], ...]]  # row number, then (column number, cell) of every cell with content


def cells_source(rows: Sequence[Row], separator: str = "", certain: bool = True) -> dict[str, Any]:
    return {"separator": separator, "certain": certain,
            "rows": [[number, [[column, cell.kind, cell.text] for column, cell in cells]] for number, cells in rows]}


def _number(value: Any, most: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= most


def _row(value: Any) -> Row:
    if not (isinstance(value, list) and len(value) == 2 and _number(value[0], 10**9) and isinstance(value[1], list)):
        raise ValueError("CELLS_INVALID")
    last, cells = 0, []
    for item in value[1]:
        if not (isinstance(item, list) and len(item) == 3 and _number(item[0], 10**8) and item[0] > last
                and isinstance(item[1], str) and item[1] in tuple("tnbedf") and isinstance(item[2], str)):
            raise ValueError("CELLS_INVALID")
        last = item[0]
        cells.append((last, Cell(item[2], item[1])))
    return value[0], tuple(cells)


def checked_cells(value: Any) -> tuple[str, bool, tuple[Row, ...]]:
    """(separator, certain, rows) of what ``cells_source`` made; ``ValueError`` for anything else."""
    if not (isinstance(value, Mapping) and set(value) == {"separator", "certain", "rows"} and isinstance(value["rows"], list)
            and value["separator"] in ("", *SEPARATORS) and isinstance(value["certain"], bool)):
        raise ValueError("CELLS_INVALID")
    return value["separator"], value["certain"], tuple(map(_row, value["rows"]))
