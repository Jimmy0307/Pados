# SPDX-License-Identifier: AGPL-3.0-only
"""The preview as one static SVG: lines and words only. No script, link, style sheet, font or outside file can be in it,
because every number is written by PADOS and every word is escaped."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pados.work_kinds.contract import ToolRefused
from pados.work_kinds.writing import xml_text

_INK, _SURFACE, _MARGIN, _WIDTH = "#191919", "#ffffff", 200, 1000
_FONT = "system-ui, 'Noto Sans TC', 'Microsoft JhengHei', sans-serif"


def _way(line: list[int]) -> str:
    points = [f"{int(x)} {int(y)}" for x, y in zip(line[::2], line[1::2], strict=True)]
    if not points:
        raise ValueError("EMPTY_LINE")
    return f"M{points[0]}h0" if len(points) == 1 else f"M{'L'.join(points)}"


def svg(preview: Mapping[str, Any], title: str) -> bytes:
    """The record comes from the store. What is no number there is no picture, and nothing of it is written."""
    try:
        return _svg(preview, title)
    except (TypeError, ValueError, OverflowError, IndexError, ZeroDivisionError):
        raise ToolRefused("WORK_DOCUMENT_IMPORT_AGAIN", title[:80]) from None


def _svg(preview: Mapping[str, Any], title: str) -> bytes:
    wide, high = (int(value) + 2 * _MARGIN for value in preview["size"])
    height = max(1, round(_WIDTH * high / wide))
    words = [f'<text x="{int(x)}" y="{int(y)}" font-size="{int(size)}" text-anchor="{xml_text(side)}" '
             f'transform="rotate({float(turn)} {int(x)} {int(y)})">{xml_text(text)}</text>' for x, y, size, turn, side, text in preview["words"]]
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{-_MARGIN} {-_MARGIN} {wide} {high}" width="{_WIDTH}" height="{height}" role="img">',
             f"<title>{xml_text(title)}</title>", f'<rect x="{-_MARGIN}" y="{-_MARGIN}" width="{wide}" height="{high}" fill="{_SURFACE}"/>',
             f'<path fill="none" stroke="{_INK}" stroke-width="{max(1, max(wide, high) // 1000)}" stroke-linecap="round" d="{"".join(map(_way, preview["lines"]))}"/>',
             f'<g fill="{_INK}" font-family="{xml_text(_FONT)}">', *words, "</g>", "</svg>"]
    return ("\n".join(lines) + "\n").encode("utf-8")
