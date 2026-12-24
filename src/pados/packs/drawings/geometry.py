# SPDX-License-Identifier: AGPL-3.0-only
"""Shapes of a drawing as lines seen from above, for the extents and the preview. Everything here is bounded.

A curve becomes short lines through its quarter points, so the extents of a circle are exact. A shape with a coordinate
that is no usable number is left out as a whole and counted by the reader.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

Point = tuple[float, float, float]
Matrix = tuple[float, ...]  # three rows of four: the third dimension matters for blocks seen from below
IDENTITY: Matrix = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0)
_STEP = math.pi / 24
_SPLINE_MAX = 400


@dataclass(frozen=True, slots=True)
class Path:
    layer: str
    points: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class Words:
    layer: str
    at: Point
    height: float
    rotation: float  # degrees
    align: str  # start, middle or end
    text: str


@dataclass(frozen=True, slots=True)
class Placed:
    """A block in its places. ``whole`` is False when an array has more places than are kept: then these are its corners."""

    layer: str
    block: str
    matrices: tuple[Matrix, ...]
    whole: bool = True


Shape = Path | Words | Placed


def times(a: Matrix, b: Matrix) -> Matrix:
    rows = []
    for row in (0, 4, 8):
        x, y, z, moved = a[row:row + 4]
        rows += [x * b[0] + y * b[4] + z * b[8], x * b[1] + y * b[5] + z * b[9], x * b[2] + y * b[6] + z * b[10],
                 x * b[3] + y * b[7] + z * b[11] + moved]
    return tuple(rows)


def moved(m: Matrix, point: Point) -> Point:
    x, y, z = point
    return (m[0] * x + m[1] * y + m[2] * z + m[3], m[4] * x + m[5] * y + m[6] * z + m[7],
            m[8] * x + m[9] * y + m[10] * z + m[11])


def _cross(a: Point, b: Point) -> Point:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a: Point) -> Point:
    size = math.hypot(*a)
    return (a[0] / size, a[1] / size, a[2] / size) if size > 1e-12 else (0.0, 0.0, 1.0)


def object_plane(normal: Point) -> Matrix:
    """The arbitrary axis algorithm of the DXF reference: from the plane of a flat entity to the drawing."""
    z = _unit(normal)
    if z == (0.0, 0.0, 1.0):
        return IDENTITY
    x = _unit(_cross((0.0, 1.0, 0.0) if abs(z[0]) < 1 / 64 and abs(z[1]) < 1 / 64 else (0.0, 0.0, 1.0), z))
    y = _unit(_cross(z, x))
    return (x[0], y[0], z[0], 0.0, x[1], y[1], z[1], 0.0, x[2], y[2], z[2], 0.0)


def placement(at: Point, scale: Point, degrees: float, plane: Matrix) -> Matrix:
    turn = math.radians(math.fmod(degrees, 360.0))
    c, s = math.cos(turn), math.sin(turn)
    local: Matrix = (c * scale[0], -s * scale[1], 0.0, at[0], s * scale[0], c * scale[1], 0.0, at[1], 0.0, 0.0, scale[2], at[2])
    return times(plane, local)


def from_base(base: Point) -> Matrix:
    """The base point of a block is what stands at the insertion point."""
    return (1.0, 0.0, 0.0, -base[0], 0.0, 1.0, 0.0, -base[1], 0.0, 0.0, 1.0, -base[2])


def arc(centre: Point, radius: float, start: float, end: float) -> list[Point]:
    """Counter-clockwise, angles in radians."""
    end = start + math.fmod(end - start, math.tau)
    if end <= start + 1e-12:
        end += math.tau
    inside = range(math.floor(start / _STEP) + 1, math.ceil(end / _STEP))
    return [(centre[0] + radius * math.cos(angle), centre[1] + radius * math.sin(angle), centre[2])
            for angle in (start, *(step * _STEP for step in inside), end)]


def ellipse(centre: Point, major: Point, normal: Point, ratio: float, start: float, end: float) -> list[Point]:
    minor = _cross(_unit(normal), major)
    return [(centre[0] + major[0] * x + minor[0] * ratio * y, centre[1] + major[1] * x + minor[1] * ratio * y,
             centre[2] + major[2] * x + minor[2] * ratio * y) for x, y, _ in arc((0.0, 0.0, 0.0), 1.0, start, end)]


def with_bulges(points: Sequence[tuple[Point, float]], closed: bool) -> list[Point]:
    """A polyline; ``bulge`` is the tangent of a quarter of the angle of the arc to the next point."""
    found: list[Point] = []
    pairs = zip(points, [*points[1:], points[0]] if closed else points[1:], strict=False)
    for (first, bulge), (second, _) in pairs:
        found.append(first)
        chord = math.hypot(second[0] - first[0], second[1] - first[1])
        if not bulge or chord < 1e-12 or abs(bulge) > 1e6:
            continue
        radius = chord * (1 + bulge * bulge) / (4 * bulge)
        turn = math.atan2(second[1] - first[1], second[0] - first[0]) + math.pi / 2 - 2 * math.atan(bulge)
        centre = (first[0] + radius * math.cos(turn), first[1] + radius * math.sin(turn), first[2])
        angles = [math.atan2(point[1] - centre[1], point[0] - centre[0]) for point in (first, second)]
        way = arc(centre, abs(radius), *(angles if bulge > 0 else reversed(angles)))
        found += (way if bulge > 0 else way[::-1])[1:-1]
    return [*found, points[0][0] if closed else points[-1][0]] if points else []


def spline(degree: int, knots: Sequence[float], control: Sequence[Point], weights: Sequence[float]) -> list[Point] | None:
    """De Boor's method. None when the numbers do not describe a curve."""
    count = len(control)
    if not 1 <= degree <= 10 or count <= degree or len(knots) != count + degree + 1 or any(
            a > b for a, b in zip(knots, knots[1:], strict=False)) or knots[degree] >= knots[count]:
        return None
    rational = weights if len(weights) == count and all(weight > 0 for weight in weights) else [1.0] * count
    lifted = [(x * w, y * w, z * w, w) for (x, y, z), w in zip(control, rational, strict=True)]
    first, last = knots[degree], knots[count]
    steps = min(_SPLINE_MAX, 8 * (count - degree))
    found: list[Point] = []
    span = degree
    for step in range(steps + 1):
        at = first + (last - first) * step / steps
        while span < count - 1 and at >= knots[span + 1]:
            span += 1
        work = list(lifted[span - degree:span + 1])
        for level in range(1, degree + 1):
            for index in range(degree, level - 1, -1):
                low = knots[index + span - degree]
                size = knots[index + 1 + span - level] - low
                part = (at - low) / size if size > 0 else 0.0
                work[index] = tuple((1 - part) * a + part * b  # type: ignore[assignment]
                                    for a, b in zip(work[index - 1], work[index], strict=True))
        x, y, z, w = work[degree]
        found.append((x / w, y / w, z / w))
    return found


def usable(points: Iterable[Sequence[float]], limit: float) -> bool:
    return all(math.isfinite(value) and abs(value) <= limit for point in points for value in point)
