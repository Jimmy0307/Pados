# SPDX-License-Identifier: AGPL-3.0-only
"""One static SVG for one column: a histogram for numbers, bars for categories. No script, link, font or outside file.

One hue on white; every bar has its count as text, so nothing is told by colour alone.
"""
from __future__ import annotations

import math
import unicodedata
from collections.abc import Sequence
from fractions import Fraction

from pados.packs.statistics.describe import ColumnSummary, Holds, counts_rows
from pados.work_kinds.writing import xml_text

BARS_MAX = 12
_SURFACE, _INK, _QUIET, _GRID, _BAR = "#ffffff", "#191919", "#666666", "#dddddd", "#257de0"
_WIDTH, _LEFT, _RIGHT, _TOP = 640, 24, 24, 64
_FONT = "system-ui, 'Noto Sans TC', 'Microsoft JhengHei', sans-serif"


def _short(text: str, room: int) -> str:
    """Cut to ``room`` columns; a wide character (Chinese) takes two."""
    used, kept = 0, ""
    for character in " ".join(text.split()):
        used += 2 if unicodedata.east_asian_width(character) in "WF" else 1
        if used > room:
            return f"{kept}…"
        kept += character
    return kept


def _text(x: float, y: float, value: str, *, size: int = 12, ink: str = _QUIET, anchor: str = "start",
          weight: str = "400") -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{ink}" text-anchor="{anchor}" '
            f'font-weight="{weight}">{xml_text(value)}</text>')


def _frame(title: str, subtitle: str, height: int, marks: Sequence[str], description: str) -> bytes:
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_WIDTH} {height}" width="{_WIDTH}" height="{height}" '
             f'role="img" font-family="{xml_text(_FONT)}">',
             f"<title>{xml_text(title)}</title>", f"<desc>{xml_text(description)}</desc>",
             f'<rect width="{_WIDTH}" height="{height}" fill="{_SURFACE}"/>',
             _text(_LEFT, 26, _short(title, 70), size=16, ink=_INK, weight="600"), _text(_LEFT, 46, subtitle), *marks, "</svg>"]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _step(span: Fraction, bins: int) -> Fraction:
    """The next width of 1, 2 or 5 times a power of ten, so that the edges are easy to read."""
    rough = span / bins
    power = Fraction(10) ** math.floor(math.log10(rough))
    return next(power * size for size in (1, 2, 5, 10, 20) if power * size >= rough)


def bins_of(values: Sequence[Fraction]) -> list[tuple[Fraction, Fraction, int]]:
    """Equal intervals [from, to) that hold every value."""
    low, high = min(values), max(values)
    if low == high:
        return [(low, high, len(values))]
    step = _step(high - low, min(BARS_MAX, max(5, math.ceil(math.log2(len(values)) + 1))))
    first, last = math.floor(low / step), math.floor(high / step)
    counts = [0] * (last - first + 1)
    for value in values:
        counts[math.floor(value / step) - first] += 1
    return [((first + number) * step, (first + number + 1) * step, count) for number, count in enumerate(counts)]


def edge(value: Fraction) -> str:
    return f"{float(value):.10g}"


def histogram(column: ColumnSummary, subtitle: str) -> bytes:
    bins = bins_of([value for value in column.values if value is not None])
    height, base = 300, 252
    room = (_WIDTH - _LEFT - _RIGHT) / len(bins)
    top = max(count for _, _, count in bins)
    marks = [f'<line x1="{_LEFT}" y1="{base}" x2="{_WIDTH - _RIGHT}" y2="{base}" stroke="{_GRID}"/>']
    every = math.ceil(len(bins) * max(len(edge(low)) for low, _, _ in bins) / 70)
    for number, (low, high, count) in enumerate(bins):
        x, tall = _LEFT + number * room, (base - _TOP - 20) * count / top
        if count:
            marks += [f'<rect x="{x + 1:.1f}" y="{base - tall:.1f}" width="{room - 2:.1f}" height="{tall:.1f}" fill="{_BAR}"/>',
                      _text(x + room / 2, base - tall - 5, str(count), ink=_INK, anchor="middle")]
        if low == high:
            marks.append(_text(x + room / 2, base + 18, edge(low), anchor="middle"))
        elif number % every == 0:
            marks.append(_text(x, base + 18, edge(low), anchor="middle" if number else "start"))
    if bins[-1][0] != bins[-1][1] and len(bins) % every == 0:
        marks.append(_text(_WIDTH - _RIGHT, base + 18, edge(bins[-1][1]), anchor="end"))
    told = "; ".join(f"{edge(low)} - {edge(high)}: {count}" for low, high, count in bins)
    return _frame(column.name, subtitle, height, marks, told)


def bars(column: ColumnSummary, subtitle: str, others: str) -> bytes:
    shown = column.frequencies[:BARS_MAX]
    left = column.count - sum(count for _, count in shown)
    names, room, top = 200, _WIDTH - _LEFT - _RIGHT - 200 - 60, max(count for _, count in shown)
    marks = []
    for number, (name, count) in enumerate(shown):
        y, wide = _TOP + number * 24, room * count / top
        marks += [_text(_LEFT + names - 8, y + 14, _short(name, 26), ink=_INK, anchor="end"),
                  f'<rect x="{_LEFT + names}" y="{y + 2}" width="{wide:.1f}" height="16" fill="{_BAR}"/>',
                  _text(_LEFT + names + wide + 6, y + 14, str(count), ink=_INK)]
    if left:  # as words: one bar for everything else would dwarf the others
        marks.append(_text(_LEFT + names, _TOP + len(shown) * 24 + 16, f"{others}: {left}"))
    height = _TOP + len(shown) * 24 + (32 if left else 16)
    marks.append(f'<line x1="{_LEFT + names}" y1="{_TOP}" x2="{_LEFT + names}" y2="{_TOP + len(shown) * 24}" stroke="{_GRID}"/>')
    return _frame(column.name, subtitle, height, marks, "; ".join(f"{_short(name, 60)}: {count}" for name, count in (*shown, *([(others, left)] if left else []))))


def worth_a_chart(column: ColumnSummary) -> bool:
    """Not for an empty column, a single value, a row number, or text where nearly every row differs (names, notes)."""
    if column.holds is Holds.NUMBERS:
        return column.distinct > 1 and not counts_rows(column.values)
    return column.holds is Holds.TEXT and 1 < column.distinct <= max(BARS_MAX, column.count // 4)
