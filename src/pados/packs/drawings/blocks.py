# SPDX-License-Identifier: AGPL-3.0-only
"""How often a block is there when blocks stand inside blocks. No recursion: a hostile file nests them without end."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

MODEL, PAPER = "", "*PAPER"  # the places that are no block; no block can have these names
PICTURE = "*D"  # the block that holds the picture of a dimension; its arrows are blocks too, and nobody counts them
MANY = 10**12  # counting stops here: thirty nested blocks of two are enough to pass it


@dataclass(frozen=True)
class Uses:
    model: Mapping[str, int]
    paper: Mapping[str, int]
    endless: frozenset[str]  # blocks that contain themselves, directly or through others, or that contain such a block
    unknown: frozenset[str]  # blocks inside those: how often they are there has no answer


def _order(inside: Mapping[str, Mapping[str, int]], names: set[str]) -> tuple[list[str], frozenset[str]]:
    """Every block after the blocks that it contains, and those for which there is no such order."""
    parents: dict[str, set[str]] = defaultdict(set)
    waiting = {name: sum(1 for child in inside.get(name, {}) if child in names) for name in names}
    for name in names:
        for child in inside.get(name, {}):
            if child in names:
                parents[child].add(name)
    ready, order = sorted(name for name, count in waiting.items() if not count), []
    while ready:
        name = ready.pop()
        order.append(name)
        for parent in sorted(parents[name]):
            waiting[parent] -= 1
            if not waiting[parent]:
                ready.append(parent)
    return order, frozenset(names - set(order))


def _reached(inside: Mapping[str, Mapping[str, int]], start: frozenset[str]) -> frozenset[str]:
    found, left = set(start), list(start)
    while left:
        for child in inside.get(left.pop(), {}):
            if child not in found:
                found.add(child)
                left.append(child)
    return frozenset(found)


def count_uses(inside: Mapping[str, Mapping[str, int]], names: set[str]) -> Uses:
    """``inside``: place -> block -> how many references stand there. What only draws a dimension does not count."""
    order, endless = _order(inside, names)

    def total(place: str) -> dict[str, int]:
        found: dict[str, int] = defaultdict(int)
        for name, count in inside.get(place, {}).items():
            found[name] = min(MANY, count)
        for name in reversed(order):
            if name.startswith(PICTURE):
                continue
            for child, count in inside.get(name, {}).items() if found.get(name) else ():
                found[child] = min(MANY, found[child] + found[name] * count)
        return dict(found)

    placed = endless & _reached(inside, frozenset({MODEL, PAPER}))
    return Uses(total(MODEL), total(PAPER), endless, _reached(inside, placed) - endless)
