# SPDX-License-Identifier: AGPL-3.0-only
"""Where the lines of a text stand and where the copies of a block stand. Near enough for a preview, not for a plot."""
from __future__ import annotations

import math

from pados.packs.drawings.entity import Entity
from pados.packs.drawings.geometry import Matrix, Point, Words, moved, placement
from pados.packs.drawings.tags import whole

_LINE_SPACE, _LINES_MAX, _SHOWN = 1.6, 50, 200
_COPIES_MAX = 1_000
_ALIGN = ("start", "middle", "end")


def _anchor(entity: Entity) -> tuple[Point, str, float]:
    """(point, side, how far the first baseline is below the point, in heights) of a TEXT."""
    side, level = whole(entity.first.get(72)), whole(entity.first.get(73))
    second = (side or level) and side not in (3, 5) and 11 in entity.first
    at = entity.point(11 if second else 10)
    if not second:
        return at, "start", 0.0
    return at, "middle" if side in (1, 4) else "end" if side == 2 else "start", {2: 0.5, 3: 1.0}.get(level, 0.5 if side == 4 else 0.0)


def _anchor_of_paragraph(entity: Entity, rows: int) -> tuple[Point, str, float]:
    place = min(9, max(1, whole(entity.first.get(71), 1))) - 1
    below = (1.0, 0.5 - (rows - 1) * _LINE_SPACE / 2, -(rows - 1) * _LINE_SPACE)[place // 3]
    return entity.point(10), _ALIGN[place % 3], below


def _turn(entity: Entity) -> float:
    if entity.kind == "MTEXT" and 11 in entity.first and 50 not in entity.first:
        x, y, _ = entity.point(11)
        return math.degrees(math.atan2(y, x))
    return math.fmod(entity.number(50), 360.0)


def written(entity: Entity, layer: str, text: str) -> list[Words]:
    rows = [row for row in text.split("\n")][:_LINES_MAX]
    flat = entity.kind != "MTEXT"
    at, side, below = _anchor(entity) if flat else _anchor_of_paragraph(entity, len(rows))
    height, turn = abs(entity.number(40, 1.0)), _turn(entity)
    plane, angle = entity.plane(), math.radians(turn)
    found = []
    for number, row in enumerate(rows):
        down = height * (below + number * _LINE_SPACE)
        point = (at[0] + down * math.sin(angle), at[1] - down * math.cos(angle), at[2])
        if row.strip():
            found.append(Words(layer, moved(plane, point) if flat else point, height, turn, side, row[:_SHOWN]))
    return found


def places(entity: Entity, columns: int, rows: int) -> tuple[Matrix, ...]:
    """The places of a reference, which can be an array. Of a very large array only the corners."""
    at, turn, plane = entity.point(10), entity.number(50), entity.plane()
    scale = (entity.number(41, 1.0), entity.number(42, 1.0), entity.number(43, 1.0))
    wide, high = entity.number(44), entity.number(45)
    many = columns * rows > _COPIES_MAX
    across = sorted({0, columns - 1}) if many else range(columns)
    up = sorted({0, rows - 1}) if many else range(rows)
    c, s = math.cos(math.radians(math.fmod(turn, 360.0))), math.sin(math.radians(math.fmod(turn, 360.0)))
    return tuple(placement((at[0] + c * x * wide - s * y * high, at[1] + s * x * wide + c * y * high, at[2]), scale, turn, plane)
                 for y in up for x in across)
