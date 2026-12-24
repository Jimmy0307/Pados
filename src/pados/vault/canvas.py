# SPDX-License-Identifier: AGPL-3.0-only
"""The map of a project as one Obsidian Canvas file (JSON Canvas 1.0): each card is a note, each line is a link.

The file is written next to the notes and names them by their path in the vault. It holds no text of its own, so there is
nothing in it to import. Moving a card in Obsidian changes the file; PADOS then leaves it alone, like any edited note, until
the person deletes it.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from itertools import batched
from typing import Any

from pados.vault.notes import Record

NAME = "Project map.canvas"
MAX_BYTES = 16 * 1024 * 1024
WIDTH, HEIGHT, GAP, HEAD, ROWS = 320, 120, 40, 60, 12
# From left to right, with one of the six colours JSON Canvas names by number.
_GROUPS = (("project", "專案 Project", "6"), ("goal", "目標 Goals", "5"), ("task", "工作 Tasks", "4"),
           ("decision", "決策 Decisions", "3"), ("memory", "記憶 Memory", "2"), ("documents", "文件 Documents", "1"),
           ("evidence", "證據 Evidence", "1"))


def _identity(*parts: str) -> str:
    """Stable, so that an unchanged project gives the same file, byte for byte."""
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def _group(kind: str, label: str, colour: str, records: Sequence[Record], paths: Mapping[str, str],
           left: int) -> tuple[list[dict[str, Any]], int]:
    """The box of one kind with its cards, and where the next box starts."""
    columns = list(batched(records, ROWS))
    width = len(columns) * (WIDTH + GAP) + GAP
    height = HEAD + len(columns[0]) * (HEIGHT + GAP)
    nodes: list[dict[str, Any]] = [{"id": _identity("group", kind), "type": "group", "x": left, "y": 0, "width": width,
                                    "height": height, "color": colour, "label": label}]
    nodes += [{"id": _identity(record.key), "type": "file", "file": paths[record.key],
               "x": left + GAP + place * (WIDTH + GAP), "y": HEAD + row * (HEIGHT + GAP), "width": WIDTH, "height": HEIGHT,
               "color": colour} for place, column in enumerate(columns) for row, record in enumerate(column)]
    return nodes, left + width + 2 * GAP


def _edges(records: Sequence[Record], paths: Mapping[str, str]) -> Iterator[dict[str, Any]]:
    """One line for each pair: a goal and its task name each other in the notes. The project points at its goals only."""
    drawn: set[frozenset[str]] = set()
    for record in records:
        for link in record.links:
            pair = frozenset((record.key, link.key))
            if link.key not in paths or len(pair) == 1 or pair in drawn:
                continue
            if record.kind == "project" and not link.key.startswith("goal:"):
                continue
            drawn.add(pair)
            yield {"id": _identity(record.key, link.key), "fromNode": _identity(record.key), "fromSide": "right",
                   "toNode": _identity(link.key), "toSide": "left", "label": link.label}


def render(records: Sequence[Record], paths: Mapping[str, str]) -> str:
    """``paths``: the note of each record, relative to the vault."""
    nodes: list[dict[str, Any]] = []
    left = 0
    for kind, label, colour in _GROUPS:
        if chosen := [record for record in records if record.kind == kind]:
            made, left = _group(kind, label, colour, chosen, paths, left)
            nodes += made
    return json.dumps({"nodes": nodes, "edges": list(_edges(records, paths))}, ensure_ascii=False, indent=1) + "\n"
