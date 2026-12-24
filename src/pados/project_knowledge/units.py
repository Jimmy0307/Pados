# SPDX-License-Identifier: AGPL-3.0-only
"""A unit: a piece of a document that a person can find again in the original file.

``anchor`` is structured data for one of seven kinds: ``page`` (PDF, OCR), ``lines`` (text, Markdown, HTML source),
``blocks`` (Word paragraphs and tables), ``slide`` (PowerPoint; ``part`` is ``notes`` for the speaker
notes), ``cells`` (spreadsheet or CSV range), ``json`` (path) and ``drawing`` (``part``; for ``texts`` the place, layer and handles). ``anchor_label`` turns it into the short text shown next to a quotation.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from pados.work_kinds.contract import drawing_label

UNIT_CHARS = 1500  # below the 1800-character chunk size, so an ordinary unit is one chunk with one exact anchor


@dataclass(frozen=True)
class Unit:
    anchor: dict[str, Any]
    text: str
    section: str | None = None
    # What a tool needs to read the part exactly as it is in the file, because ``text`` is made for people and search.
    # ``cells``: ``pados.work_kinds.cells.cells_source``. ``lines`` of text and Markdown: how many empty lines stand before
    # ``text``. ``drawing``: ``pados.work_kinds.records``. None: the format has nothing of the kind, or the document is too long for a tool.
    source: Any = None


@dataclass(frozen=True)
class Piece:
    """The smallest addressable part of a file: one line, one paragraph, one row, one JSON value."""

    position: int
    text: str
    section: str | None = None
    starts_unit: bool = False


def group(pieces: Iterable[Piece]) -> Iterator[list[Piece]]:
    """Consecutive pieces up to ``UNIT_CHARS``; a heading always starts a new unit."""
    current: list[Piece] = []
    size = 0
    for piece in pieces:
        if current and (piece.starts_unit or size + len(piece.text) > UNIT_CHARS):
            yield current
            current, size = [], 0
        current.append(piece)
        size += len(piece.text) + 1
    if current:
        yield current


def anchor_label(anchor: dict[str, Any]) -> str:
    kind = anchor.get("kind")
    if kind == "page":
        return f"p. {anchor['page']}"
    if kind == "slide":
        return f"slide {anchor['slide']}{' (speaker notes)' if anchor.get('part') == 'notes' else ''}"
    if kind == "cells":
        sheet = f"{anchor['sheet']}!" if anchor.get("sheet") else ""
        first, _, last = str(anchor["range"]).partition(":")
        return f"{sheet}{first}" if last in ("", first) else f"{sheet}{first}:{last}"
    if kind == "json":
        return str(anchor["path"])
    if kind == "drawing":
        return drawing_label(anchor)
    first, last = (("line_start", "line_end") if kind == "lines" else ("block_start", "block_end"))
    start, end = anchor[first], anchor[last]
    name = "L" if kind == "lines" else "block "
    return f"{name}{start}" if start == end else f"{name}{start}-{end}"
