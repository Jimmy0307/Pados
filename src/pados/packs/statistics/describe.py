# SPDX-License-Identifier: AGPL-3.0-only
"""The numbers of a data summary: columns, groups and correlation. Pure functions over a ``Table``.

Sums, means and variances are exact fractions of the decimals in the table; only the shown value is rounded. Quartiles
interpolate between neighbours (type 7, as QUARTILE.INC in Excel); the standard deviation is that of a sample (n - 1).
"""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from pados.work_kinds.cells import DATE, looks_numeric
from pados.work_kinds.contract import ToolRefused
from pados.work_kinds.tables import Table, column_letters

GROUPS_MAX = 50
PAIRS_MIN, DIFFERENT_MIN, CORRELATED_MAX = 10, 3, 20


class Holds(StrEnum):
    NUMBERS = "NUMBERS"
    TEXT = "TEXT"
    NOTHING = "NOTHING"


@dataclass(frozen=True)
class Numbers:
    count: int
    minimum: Fraction
    q1: Fraction
    median: Fraction
    q3: Fraction
    maximum: Fraction
    mean: Fraction
    deviation: float | None  # None for a single value


@dataclass(frozen=True)
class ColumnSummary:
    name: str
    holds: Holds
    count: int  # cells with a value
    missing: int
    distinct: int
    numbers: Numbers | None
    frequencies: tuple[tuple[str, int], ...]  # most frequent first, then in the order of the table
    odd_numbers: int  # cells of a TEXT column that are numbers
    odd_cell: str  # the first cell of a mostly numeric column that is not a number
    values: tuple[Fraction | None, ...]  # by row; None is no value
    like_numbers: tuple[tuple[str, int, str], ...] = ()  # (reason, how many, first cell) of texts that look like numbers
    dates: int = 0


@dataclass(frozen=True)
class Correlation:
    first: str
    second: str
    rows: int
    r: float


@dataclass(frozen=True)
class Group:
    name: str
    rows: int
    numbers: tuple[tuple[str, Numbers | None], ...]


def quantile(ordered: Sequence[Fraction], part: Fraction) -> Fraction:
    place = (len(ordered) - 1) * part
    low = math.floor(place)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (place - low)


def root(value: Fraction) -> float:
    """The square root, also of a value too small or too large for a double."""
    half = (value.numerator.bit_length() - value.denominator.bit_length()) // 2
    return math.ldexp(math.sqrt(value / Fraction(4) ** half), half)


def numbers(values: Sequence[Fraction]) -> Numbers | None:
    if not values:
        return None
    ordered, count = sorted(values), len(values)
    mean = sum(ordered, Fraction(0)) / count
    spread = sum(((value - mean) ** 2 for value in ordered), Fraction(0))
    return Numbers(count, ordered[0], quantile(ordered, Fraction(1, 4)), quantile(ordered, Fraction(1, 2)),
                   quantile(ordered, Fraction(3, 4)), ordered[-1], mean,
                   root(spread / (count - 1)) if count > 1 else None)


def column_name(table: Table, index: int) -> str:
    return table.header[index] or column_letters(table.positions[index])


def describe(table: Table, index: int) -> ColumnSummary:
    cells = [row[index] for row in table.rows]
    parsed = [table.number(number, index) if cell else None for number, cell in enumerate(cells)]
    filled = [cell for cell in cells if cell]
    real = [value for value in parsed if value is not None]
    all_numbers = bool(filled) and len(real) == len(filled)
    odd = next((number for number, cell in enumerate(cells) if cell and parsed[number] is None), 0)
    counted = Counter(filled)
    like: dict[str, list[str]] = {}
    for number, row in enumerate(table.cells):
        if reason := looks_numeric(row[index]):
            like.setdefault(reason, []).append(table.at(number, index))
    return ColumnSummary(
        column_name(table, index), Holds.NOTHING if not filled else Holds.NUMBERS if all_numbers else Holds.TEXT,
        len(filled), len(cells) - len(filled), len(set(real)) if all_numbers else len(counted),
        numbers(real) if all_numbers else None, tuple(sorted(counted.items(), key=lambda item: -item[1])),
        0 if all_numbers else len(real), "" if all_numbers or not real else table.at(odd, index),
        tuple(parsed) if all_numbers else (), tuple((reason, len(places), places[0]) for reason, places in like.items()),
        sum(row[index].kind == DATE for row in table.cells))


def counts_rows(values: Sequence[Fraction | None]) -> bool:
    """1, 2, 3 ... down the table: a row number, not a measurement."""
    return len(values) > 1 and None not in values and all(
        after is not None and before is not None and after - before == 1
        for before, after in zip(values, values[1:], strict=False))


def comparable(columns: Sequence[ColumnSummary]) -> list[ColumnSummary]:
    """Columns for which a correlation can mean something: numbers, several different ones, not a row number."""
    return [item for item in columns if item.holds is Holds.NUMBERS and item.distinct >= DIFFERENT_MIN
            and not counts_rows(item.values)]


def _centred(values: Sequence[Fraction]) -> list[int]:
    """Whole numbers in proportion to the distances from the mean: far from zero a double would lose exactly these."""
    scale = math.lcm(*(value.denominator for value in values))
    whole = [value.numerator * (scale // value.denominator) for value in values]
    total = sum(whole)
    return [len(whole) * value - total for value in whole]


def pearson(first: Sequence[Fraction], second: Sequence[Fraction]) -> float | None:
    """Exact up to the last step."""
    a, b = _centred(first), _centred(second)
    size = sum(value * value for value in a) * sum(value * value for value in b)
    both = sum(x * y for x, y in zip(a, b, strict=True))
    return None if not size else max(-1.0, min(1.0, math.copysign(root(Fraction(both * both, size)), both)))


def correlations(columns: Sequence[ColumnSummary]) -> list[Correlation]:
    found = []
    usable = comparable(columns)[:CORRELATED_MAX]
    for number, first in enumerate(usable):
        for second in usable[number + 1:]:
            pairs = [(x, y) for x, y in zip(first.values, second.values, strict=True)
                     if x is not None and y is not None]
            enough = len(pairs) >= PAIRS_MIN and min(len({x for x, _ in pairs}), len({y for _, y in pairs})) >= DIFFERENT_MIN
            r = pearson([x for x, _ in pairs], [y for _, y in pairs]) if enough else None
            if r is not None:
                found.append(Correlation(first.name, second.name, len(pairs), r))
    return found


def groups(table: Table, columns: Sequence[ColumnSummary], by: int) -> list[Group]:
    """One group for each value of a column, in the order of the table; "" holds the rows without a value."""
    members: dict[str, list[int]] = {}
    for number, row in enumerate(table.rows):
        members.setdefault(row[by], []).append(number)
    if len(members) > GROUPS_MAX:
        raise ToolRefused("TABLE_TOO_MANY_GROUPS", str(GROUPS_MAX))
    measured = [item for index, item in enumerate(columns) if item.holds is Holds.NUMBERS and index != by]
    return [Group(name, len(rows), tuple(
        (item.name, numbers([value for row in rows if (value := item.values[row]) is not None])) for item in measured))
        for name, rows in members.items()]
