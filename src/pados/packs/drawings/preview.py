# SPDX-License-Identifier: AGPL-3.0-only
"""Model space spread out into lines: its extents, and a small picture as whole numbers on a grid.

A block is drawn at each of its places, so the work is limited by steps, not by the size of the file.
"""
from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from pados.packs.drawings.blocks import MODEL, PAPER
from pados.packs.drawings.geometry import (
    IDENTITY,
    Matrix,
    Path,
    Point,
    Words,
    from_base,
    moved,
    times,
)
from pados.packs.drawings.reader import Drawing
from pados.packs.drawings.tags import LARGEST

GRID = 10_000  # the longer side of the picture
MAX_DEPTH = 32
MAX_STEPS, MAX_DRAWN, MAX_WORDS = 1_500_000, 100_000, 10_000


class TooMuch(Exception):
    pass


@dataclass(slots=True)
class _Box:
    low: list[float] = field(default_factory=lambda: [math.inf, math.inf])
    high: list[float] = field(default_factory=lambda: [-math.inf, -math.inf])

    def add(self, x: float, y: float) -> None:
        self.low = [min(self.low[0], x), min(self.low[1], y)]
        self.high = [max(self.high[0], x), max(self.high[1], y)]


@dataclass(slots=True)
class _Spread:
    drawing: Drawing
    endless: frozenset[str]
    steps: int = 0
    whole: bool = True  # every copy of every block is there
    too_deep: bool = False
    far: int = 0  # shapes that a scale moves out of every range

    def shapes(self, place: str, matrix: Matrix, layer: str, shown: bool, depth: int) -> Iterator[tuple[bool, Path | Words, Matrix]]:
        for shape in self.drawing.shapes.get(place, ()):
            self.steps += 1 + (len(shape.points) if isinstance(shape, Path) else 0 if isinstance(shape, Words) else len(shape.matrices))
            if self.steps > MAX_STEPS:
                raise TooMuch
            # What stands on layer 0 of a block takes the layer of the reference.
            own = layer if shape.layer == "0" and depth else shape.layer
            state = self.drawing.layers[own.upper()]
            if not isinstance(shape, Path | Words):
                if shape.block in self.endless or depth >= MAX_DEPTH:
                    self.whole, self.too_deep = False, self.too_deep or shape.block not in self.endless
                    continue
                self.whole = self.whole and shape.whole
                block = self.drawing.blocks.get(shape.block)
                if block is None:
                    continue
                base = from_base(block.base)
                for one in shape.matrices:
                    yield from self.shapes(shape.block, times(times(matrix, one), base), own, shown and not state.frozen, depth + 1)
            else:
                yield shown and state.shown and not state.frozen, shape, matrix


def _place(shape: Path | Words, matrix: Matrix) -> list[Point] | None:
    points = [shape.at] if isinstance(shape, Words) else shape.points
    found = [moved(matrix, point) for point in points]
    return found if all(abs(value) <= LARGEST for point in found for value in point) else None  # false for NaN


_Written = tuple[float, float, float, float, str, str]


def _words(shape: Words, at: Point, matrix: Matrix) -> _Written:
    tall = math.hypot(matrix[1], matrix[5])
    turn = math.degrees(math.atan2(matrix[4], matrix[0])) + shape.rotation
    usable = math.isfinite(tall) and math.isfinite(turn)
    return at[0], at[1], shape.height * tall if usable else 0.0, turn if usable else 0.0, shape.align, shape.text


def _grid(box: _Box, lines: list[list[Point]], words: list[_Written]) -> dict[str, Any]:
    left, top = box.low[0], box.high[1]
    wide, high = box.high[0] - left, top - box.low[1]
    size = GRID / max(wide, high) if max(wide, high) > 1e-9 else 1.0

    def at(x: float, y: float) -> tuple[int, int]:
        return round((x - left) * size), round((top - y) * size)

    drawn = []
    for line in lines:
        flat: list[int] = []
        for x, y, _ in line:
            pair = at(x, y)
            if tuple(flat[-2:]) != pair:
                flat += pair
        drawn.append(flat)
    return {"size": [round(wide * size), round(high * size)], "lines": drawn,
            "words": [[*at(x, y), round(min(GRID, tall * size)), round(-turn % 360, 1), side, text]
                      for x, y, tall, turn, side, text in words if tall * size >= 1]}


def spread(drawing: Drawing, endless: frozenset[str], place: str = MODEL) -> dict[str, Any]:
    """``extents`` of everything, also on hidden layers, and ``preview`` of what is shown; a ``reason`` when there is none."""
    work, everything, visible = _Spread(drawing, endless), _Box(), _Box()
    lines: list[list[Point]] = []
    words: list[_Written] = []
    drawn = 0
    try:
        for shown, shape, matrix in work.shapes(place, IDENTITY, "0", True, 0):
            points = _place(shape, matrix)
            if points is None:
                work.far += 1
                continue
            for x, y, _ in points:
                everything.add(x, y)
            if not shown:
                continue
            for x, y, _ in points:
                visible.add(x, y)
            drawn += len(points)
            if drawn <= MAX_DRAWN and isinstance(shape, Path):
                lines.append(points)
            elif drawn <= MAX_DRAWN and isinstance(shape, Words) and len(words) <= MAX_WORDS:
                words.append(_words(shape, points[0], matrix))
    except TooMuch:
        return {"extents": None, "extents_reason": "TOO_MUCH", "preview": None, "reason": "TOO_MUCH", "far": work.far}
    extents = [*everything.low, *everything.high] if everything.low[0] <= everything.high[0] else None
    reason = "TOO_MUCH" if drawn > MAX_DRAWN or len(words) > MAX_WORDS else "NOTHING_TO_DRAW" if not drawn else ""
    if reason == "NOTHING_TO_DRAW" and place == MODEL and drawing.shapes.get(PAPER):
        paper = spread(drawing, endless, PAPER)
        return {**paper, "extents": extents, "extents_reason": "" if extents else "NOTHING_TO_DRAW"}
    return {"extents": extents, "extents_reason": "" if extents else "NOTHING_TO_DRAW", "far": work.far, "reason": reason,
            "preview": None if reason else {"place": "PAPER" if place == PAPER else "MODEL", "whole": work.whole,
                                            "too_deep": work.too_deep, **_grid(visible, lines, words)}}
