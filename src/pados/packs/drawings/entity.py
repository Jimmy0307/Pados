# SPDX-License-Identifier: AGPL-3.0-only
"""One entity or table entry of a DXF file, and what its group codes mean."""
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

from pados.packs.drawings.geometry import (
    Matrix,
    Point,
    arc,
    ellipse,
    moved,
    object_plane,
    spline,
    with_bulges,
)
from pados.packs.drawings.tags import Tag, Value, real, whole

MAX_POINTS = 2_000_000  # of a whole drawing


class Unusable(Exception):
    """A coordinate of the entity is no usable number."""


class Entity:
    """``first`` has the first value of each group code. An embedded object and the extended data stand apart, because they
    use the same codes for other things."""

    __slots__ = ("kind", "tags", "first", "extended")

    def __init__(self, kind: str, tags: Sequence[Tag]) -> None:
        own = next((at for at, (code, _) in enumerate(tags) if code == 101 or code >= 1000), len(tags))
        self.kind, self.tags = kind, tags[:own]
        self.extended = tags[next((at for at in range(own, len(tags)) if tags[at][0] >= 1000), len(tags)):]
        self.first: dict[int, Value] = {}
        for code, value in self.tags:
            self.first.setdefault(code, value)

    @property
    def handle(self) -> str:
        """Hexadecimal, or empty: a drawing of an old program can have none, and a hostile one can write anything."""
        raw = self.first.get(105 if self.kind == "DIMSTYLE" else 5)
        found = raw.strip().upper() if isinstance(raw, bytes) else b""
        return found.decode("ascii") if 0 < len(found) <= 16 and all(byte in b"0123456789ABCDEF" for byte in found) else ""

    def flag(self, code: int, bit: int) -> bool:
        return bool(whole(self.first.get(code)) & bit)

    def number(self, code: int, default: float = 0.0) -> float:
        found = real(self.first.get(code), default)
        if found is None:
            raise Unusable
        return found

    def point(self, code: int) -> Point:
        if code not in self.first or code + 10 not in self.first:
            raise Unusable
        return (self.number(code), self.number(code + 10), self.number(code + 20))

    def plane(self) -> Matrix:
        return object_plane((self.number(210), self.number(220), self.number(230, 1.0)) if 210 in self.first else (0.0, 0.0, 1.0))


def _all(entity: Entity, code: int) -> list[float]:
    found = [real(value) for own, value in entity.tags if own == code]
    if any(value is None for value in found):
        raise Unusable
    return [value for value in found if value is not None]


def _series(entity: Entity, code: int) -> list[Point]:
    """The points of a repeated code; a missing third dimension is zero, and one that is only sometimes there is not used."""
    x, y, z = _all(entity, code), _all(entity, code + 10), _all(entity, code + 20)
    if len(x) != len(y):
        raise Unusable
    return list(zip(x, y, z if len(z) == len(x) else [0.0] * len(x), strict=True))


def _line(entity: Entity) -> list[Point]:
    return [entity.point(10), entity.point(11)]


def _spot(entity: Entity) -> list[Point]:
    return [entity.point(10)]


def _corners(entity: Entity) -> list[Point]:
    """SOLID and TRACE name their third and fourth corner crosswise."""
    first, second, third = entity.point(10), entity.point(11), entity.point(12)
    fourth = entity.point(13) if 13 in entity.first else third
    order = [first, second, third, fourth] if entity.kind == "3DFACE" else [first, second, fourth, third]
    return [*order, first]


def _round(entity: Entity) -> list[Point]:
    start, end = (0.0, math.tau) if entity.kind == "CIRCLE" else (
        math.radians(math.fmod(entity.number(50), 360.0)), math.radians(math.fmod(entity.number(51, 360.0), 360.0)))
    return arc(entity.point(10), abs(entity.number(40)), start, end)


def _ellipse(entity: Entity) -> list[Point]:
    normal = (entity.number(210), entity.number(220), entity.number(230, 1.0)) if 210 in entity.first else (0.0, 0.0, 1.0)
    return ellipse(entity.point(10), entity.point(11), normal, entity.number(40, 1.0),
                   math.fmod(entity.number(41), math.tau), entity.number(42, math.tau))


def _light_polyline(entity: Entity) -> list[Point]:
    height, points = entity.number(38), list[tuple[Point, float]]()
    x: float | None = None
    for code, value in entity.tags:
        if code not in (10, 20, 42):
            continue
        found = real(value)
        if found is None:
            raise Unusable
        if code == 10:
            x = found
        elif code == 20 and x is not None:
            points.append(((x, found, height), 0.0))
            x = None
        elif code == 42 and points and x is None:
            points[-1] = (points[-1][0], found)
    return with_bulges(points, entity.flag(70, 1))


def _spline(entity: Entity) -> list[Point]:
    control = _series(entity, 10)
    curve = spline(whole(entity.first.get(71), 3), _all(entity, 40), control, _all(entity, 41))
    return curve or _series(entity, 11) or control


def _leader(entity: Entity) -> list[Point]:
    return _series(entity, 10)


# FLAT entities have their points in their own plane, the others in the drawing.
FLAT: Final = frozenset({"ARC", "CIRCLE", "LWPOLYLINE", "SOLID", "TRACE", "TEXT", "ATTRIB", "ATTDEF", "INSERT"})
OUTLINES: Final = {"LINE": _line, "POINT": _spot, "3DFACE": _corners, "SOLID": _corners, "TRACE": _corners, "CIRCLE": _round, "ARC": _round,
                   "ELLIPSE": _ellipse, "LWPOLYLINE": _light_polyline, "SPLINE": _spline, "LEADER": _leader}


def outline(entity: Entity) -> list[Point]:
    points = OUTLINES[entity.kind](entity)
    if entity.kind not in FLAT:
        return points
    plane = entity.plane()
    return [moved(plane, point) for point in points]


def old_polyline(entity: Entity, vertices: Sequence[Entity]) -> list[Point]:
    """POLYLINE with its VERTEX entities. The control points of a smoothed one are not part of the line."""
    solid = entity.flag(70, 8)
    own = [vertex for vertex in vertices if not vertex.flag(70, 16)]
    points = with_bulges([(vertex.point(10), 0.0 if solid else vertex.number(42)) for vertex in own], entity.flag(70, 1))
    plane = entity.plane()
    return points if solid else [moved(plane, point) for point in points]


# --- dimensions -------------------------------------------------------------------------------------------------------
KINDS: Final = ("LINEAR", "ALIGNED", "ANGULAR", "DIAMETER", "RADIUS", "ANGULAR", "ORDINATE", "OTHER")


def dimension_kind(entity: Entity) -> str:
    return "ARC_LENGTH" if entity.kind == "ARC_DIMENSION" else "RADIUS" if entity.kind == "LARGE_RADIAL_DIMENSION" \
        else KINDS[whole(entity.first.get(70)) & 7]


def _calculated(entity: Entity, kind: str) -> float | None:
    if kind in {"DIAMETER", "RADIUS"} and entity.kind == "DIMENSION":
        return math.dist(entity.point(10), entity.point(15))
    if kind not in {"ALIGNED", "LINEAR", "ORDINATE"}:
        return None
    first = entity.point(10 if kind == "ORDINATE" else 13)
    x, y, z = (b - a for a, b in zip(first, entity.point(13 if kind == "ORDINATE" else 14), strict=True))
    if kind == "ALIGNED":
        return math.hypot(x, y, z)
    if kind == "ORDINATE":
        return abs(x if entity.flag(70, 64) else y)
    turn = math.radians(math.fmod(entity.number(50), 360.0))
    return abs(x * math.cos(turn) + y * math.sin(turn))


def measured(entity: Entity, kind: str) -> tuple[float | None, str]:
    """(value, where it is from). An angle is stored in radians and shown in degrees."""
    stored = real(entity.first[42]) if 42 in entity.first else None
    if stored is not None and stored >= 0:
        return (math.degrees(stored) if kind == "ANGULAR" else stored), "STORED"
    try:
        found = _calculated(entity, kind)
    except Unusable:
        found = None
    return found, "CALCULATED" if found is not None else "MISSING"


def own_factor(entity: Entity) -> float | None:
    """The scale factor for lengths (DIMLFAC, 144) that this one dimension sets against its style."""
    pairs = zip(entity.extended, entity.extended[1:], strict=False)
    return next((real(value) for (code, name), (after, value) in pairs
                 if code == 1070 and whole(name) == 144 and after == 1040), None)
