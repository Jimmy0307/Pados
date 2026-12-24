# SPDX-License-Identifier: AGPL-3.0-only
"""One cell as it is in the file, and the rule that says when it is a number. Standard library only.

The import stores the cells of a sheet or CSV next to the text made for search (``cells_source``), because that text can
not be turned back into cells without a guess. ``checked_cells`` reads that record back and refuses any other shape.

The number rule: digits with a decimal point. A comma counts only between groups of three digits. ``1,234`` alone is one
thousand in some countries and one and a quarter in others: it is a number only when commas separate the cells of the file, or when
another cell (``1,234,567`` or ``1,234.5``) settles it. ``1.234`` is the mirror case where semicolons separate the cells, as in
countries with a decimal comma: another cell (``1.5``) has to settle it. ``007`` is a code, ``0,125`` is text.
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

TEXT, NUMBER, BOOLEAN, ERROR, DATE, UNSAVED, LENGTH = "tnbedfh"  # UNSAVED: a formula without a saved value; LENGTH: of time
KINDS = (TEXT, NUMBER, BOOLEAN, ERROR, DATE, UNSAVED, LENGTH)
SEPARATORS = (",", ";", "\t")
COLUMNS_MAX = 16_384
NUMBER_MAX = 10**15
_WHOLE = r"(?:0|[1-9][0-9]{0,15}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,4})"
_NUMBER = re.compile(rf"[+-]?(?=[0-9.])(?:{_WHOLE})?(?:\.[0-9]{{1,20}})?(?:[eE][+-]?[0-9]{{1,2}})?")
_STORED = re.compile(r"[+-]?(?=\.?[0-9])[0-9]{0,40}(?:\.[0-9]{0,40})?(?:[eE][+-]?[0-9]{1,3})?")  # as a workbook stores it
_LONE_GROUP = re.compile(r"[+-]?[1-9][0-9]{0,2},[0-9]{3}")
_LONE_POINT = re.compile(r"[+-]?[1-9][0-9]{0,2}\.[0-9]{3}")
_DECIMAL_COMMA = re.compile(r"[+-]?(?:[0-9]{1,16}|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]+(?:[eE][+-]?[0-9]{1,2})?")
_POINT_GROUPS = re.compile(r"[+-]?[1-9][0-9]{0,2}(?:\.[0-9]{3}){2,}")
_POINT = re.compile(r"[+-]?[0-9]{0,16}\.[0-9]+(?:[eE][+-]?[0-9]{1,2})?")
_SIGN = r"(?:(?:NT|US|HK)?\$|[€£¥￥])"
_GROUPS = r"[0-9]{1,3}(?:[ \u00a0\u202f'’][0-9]{3})+(?:[.,][0-9]+)?"
_MARKED = re.compile(rf"\(?[+\-−]?{_SIGN}?[ \u00a0]?[+\-−]?(?:{_GROUPS}|[0-9][0-9.,]*)[ \u00a0]?(?:{_SIGN}|[%％‰元])?\)?")
_SETTLED_GROUPS = re.compile(r"[+-]?[1-9][0-9]{0,2}(?:(?:,[0-9]{3}){2,}|(?:,[0-9]{3})+\.[0-9]+)")


class Cell(NamedTuple):
    text: str
    kind: str = TEXT


@dataclass(frozen=True)
class Marks:
    """What the commas and points of one table mean. ``thousands``: a lone ``1,234`` is one thousand. ``open_point``: a
    lone ``1.234`` can be one thousand too, because the table has a decimal comma or a point between groups (``1.234.567``), or
    because semicolons separate its cells and no other cell shows that the point is the decimal sign."""

    thousands: bool
    open_point: bool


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
    decimal = any(_decimal_comma(text) or _POINT_GROUPS.fullmatch(text) for text in texts)
    settled = separator == "," or any(_SETTLED_GROUPS.fullmatch(text) for text in texts)
    pointed = any(_POINT.fullmatch(text) and not _LONE_POINT.fullmatch(text) or "." in text and _SETTLED_GROUPS.fullmatch(text)
                  for text in texts)
    return Marks(settled and not decimal, decimal or separator == ";" and not pointed)


def ambiguous(cell: Cell, marks: Marks) -> bool:
    return cell.kind == TEXT and bool(not marks.thousands and _LONE_GROUP.fullmatch(cell.text)
                                      or marks.open_point and _LONE_POINT.fullmatch(cell.text))


def looks_numeric(cell: Cell) -> str:
    """Why a text that a person would call a number is not read as one: a short code, or ""."""
    if value_of(cell) is not None or not any(ch.isdigit() for ch in cell.text):
        return ""
    text = cell.text
    if cell.kind == NUMBER or cell.kind == TEXT and re.fullmatch(r"[+-]?[1-9][0-9]{15,}", text):
        return "LARGE"
    if cell.kind != TEXT:
        return "LENGTH" if cell.kind == LENGTH else ""
    if _decimal_comma(text):
        return "COMMA"
    if re.fullmatch(r"[+-]?0[0-9]+(?:\.[0-9]+)?", text):
        return "ZERO"
    if _MARKED.fullmatch(text) and re.search(r"[^0-9.,+-]", text):
        return "SIGN"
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
        kept.append('"')  # so that a line with nothing but quoted cells still counts as a line
        end = opening + 1
        while (end := text.find('"', end)) >= 0 and text[end + 1:end + 2] == '"':
            end += 2
        start = size if end < 0 else end + 1
    return "".join([*kept, text[start:]])


def separator_of(text: str) -> tuple[str, bool]:
    """What separates the cells, and whether that is certain.

    A sign is certain when every line has it outside quotation marks and no other sign gives a table that a person could have
    meant (``_plausible``). A text without any of the signs is one column. Otherwise a person has to say it. Either way the
    report names the sign.
    """
    outside = _outside_quotes(text)
    lines = [line for line in re.split(r"\r\n|\r|\n", outside) if line.strip(" ,;\t")]
    counts = {sign: [line.count(sign) for line in lines] for sign in SEPARATORS}
    present = [sign for sign in SEPARATORS if any(counts[sign])]
    if not present:
        return ",", True
    readable = [sign for sign in present if _splits(text, sign)] or present
    even = [sign for sign in readable if len(set(counts[sign])) == 1]
    if even == ["\t"] and len(lines) > 1:  # nobody types the same number of tabs into the text of every line
        return "\t", True
    decimals = not counts[","][:1][0] and not re.search(r"(?<![0-9]),|,(?![0-9])", outside)
    for sign in readable:
        others = [other for other in readable if other != sign and _plausible(counts[other]) and not (other == "," and decimals)]
        if all(counts[sign]) and not others:
            return sign, True
    return max(readable, key=lambda sign: counts[sign][0]), False


def _plausible(counts: Sequence[int]) -> bool:
    """A sign may separate cells: it is in the first line and in another, or in half of the lines, as below a title."""
    return bool(counts[0] and any(counts[1:])) or 2 * sum(map(bool, counts)) >= len(counts)


def _splits(text: str, separator: str) -> bool:
    try:
        return bool(separated(text, separator))
    except csv.Error:
        return False


def separated(text: str, separator: str) -> list[list[str]]:
    """Raises ``csv.Error`` when a quotation mark is not closed."""
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=separator, strict=True))


def separated_lines(text: str, separator: str) -> list[tuple[list[str], str]]:
    """Every row with the lines of the text it was made from; the lines of all rows together are the text."""
    lines, found, start = list(io.StringIO(text, newline="")), [], 0
    reader = csv.reader(iter(lines), delimiter=separator, strict=True)
    for row in reader:
        found.append((row, "".join(lines[start:reader.line_num])))
        start = reader.line_num
    return found


# --- the record of the import -----------------------------------------------------------------------------------------
Row = tuple[int, tuple[tuple[int, Cell], ...]]  # row number, then (column number, cell) of every cell with content


Area = tuple[int, int, int, int]  # of merged cells: first row, first column, last row, last column


def cells_source(rows: Sequence[Row], merged: Iterable[Sequence[int]] = ()) -> dict[str, Any]:
    """The cells of a sheet, and its merged areas that start in or above these rows."""
    return {"rows": [[number, [[column, cell.kind, cell.text] for column, cell in cells]] for number, cells in rows],
            "merged": [list(area) for area in merged]}


def text_source(lines: str, separator: str, certain: bool) -> dict[str, Any]:
    """The lines of a CSV file as they are, so that a person can still say what separates the cells."""
    return {"lines": lines, "separator": separator, "certain": certain}


def _number(value: Any, most: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= most


def _row(value: Any) -> Row:
    if not (isinstance(value, list) and len(value) == 2 and _number(value[0], 10**9) and isinstance(value[1], list)):
        raise ValueError("CELLS_INVALID")
    last, cells = 0, []
    for item in value[1]:
        if not (isinstance(item, list) and len(item) == 3 and _number(item[0], 10**8) and item[0] > last
                and isinstance(item[1], str) and item[1] in KINDS and isinstance(item[2], str)):
            raise ValueError("CELLS_INVALID")
        last = item[0]
        cells.append((last, Cell(item[2], item[1])))
    return value[0], tuple(cells)


def checked_cells(value: Any) -> tuple[Row, ...]:
    """The rows of what ``cells_source`` made; ``ValueError`` for anything else."""
    if not (isinstance(value, Mapping) and set(value) == {"rows", "merged"} and isinstance(value["rows"], list)):
        raise ValueError("CELLS_INVALID")
    return tuple(map(_row, value["rows"]))


def _area(value: Any) -> Area:
    if not (isinstance(value, list) and len(value) == 4 and all(_number(item, 10**7) for item in value)
            and value[0] <= value[2] and value[1] <= value[3] and value[:2] != value[2:]):
        raise ValueError("CELLS_INVALID")
    return value[0], value[1], value[2], value[3]


def checked_merged(value: Any) -> tuple[Area, ...]:
    """The merged areas of what ``cells_source`` made; ``ValueError`` for anything else."""
    if not (isinstance(value, Mapping) and isinstance(value.get("merged"), list)):
        raise ValueError("CELLS_INVALID")
    return tuple(map(_area, value["merged"]))


def checked_text(value: Any) -> tuple[str, str, bool]:
    """(lines, separator, certain) of what ``text_source`` made; ``ValueError`` for anything else."""
    if not (isinstance(value, Mapping) and set(value) == {"lines", "separator", "certain"} and isinstance(value["lines"], str)
            and value["separator"] in SEPARATORS and isinstance(value["certain"], bool)):
        raise ValueError("CELLS_INVALID")
    return value["lines"], value["separator"], value["certain"]
