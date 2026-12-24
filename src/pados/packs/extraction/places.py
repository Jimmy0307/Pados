# SPDX-License-Identifier: AGPL-3.0-only
"""Where a passage is in its original file, in a few words."""
from __future__ import annotations

from pados.work_kinds.contract import Passage, drawing_label


def place(passage: Passage) -> str:
    anchor = passage.anchor
    kind = anchor.get("kind")
    if kind == "page":
        return f"page {anchor['page']}"
    if kind == "slide":
        return f"slide {anchor['slide']}{' (speaker notes)' if anchor.get('part') == 'notes' else ''}"
    if kind == "cells":
        return f"{anchor['sheet']}!{anchor['range']}" if anchor.get("sheet") else str(anchor["range"])
    if kind == "drawing":
        return drawing_label(anchor)
    if kind == "json":
        return str(anchor["path"])
    first, last = ("line_start", "line_end") if kind == "lines" else ("block_start", "block_end")
    return f"{'lines' if kind == 'lines' else 'blocks'} {anchor[first]}-{anchor[last]}"
