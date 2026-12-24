# SPDX-License-Identifier: AGPL-3.0-only
"""A drawing as a project document: its words in passages that a search finds and a report can quote.

A passage holds the words of one place and one layer. Its anchor names both and the first and last handle. The record of
the drawing goes with the first passage, so a kind of work gets it without the file.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from pados.packs.drawings.facts import read_drawing

PASSAGE_CHARS = 1500  # as in the other documents: one passage is one place to find again
_WARNED = {"SOLID": "solids", "PICTURE": "media", "EMBEDDED": "embedded_objects", "PROXY": "proxy_objects", "OTHER": "other_objects"}
_COUNTED = ("TEXT_DAMAGED", "TEXT_CUT", "COORDINATES_NOT_USABLE", "HIDDEN_OBJECTS", "UNSEEN_SIGNS")


def _blocks(lines: Iterable[tuple[Any, str]]) -> Iterator[tuple[list[Any], str]]:
    kept: list[Any] = []
    own: list[str] = []
    size = 0
    for item, line in lines:
        if own and size + len(line) > PASSAGE_CHARS:
            yield kept, "\n".join(own)
            kept, own, size = [], [], 0
        kept.append(item)
        own.append(line)
        size += len(line) + 1
    if own:
        yield kept, "\n".join(own)


def _names(part: str, names: Sequence[str]) -> list[dict[str, Any]]:
    return [{"anchor": {"kind": "drawing", "part": part}, "text": text, "source": {"texts": []}}
            for _, text in _blocks((None, name) for name in names if name)]


def _words(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Texts, attributes, and what a person wrote over a measured value."""
    rows = [(row, f"{row[4]}: {row[5]}" if row[4] else row[5]) for row in record["texts"]]
    rows += [([row[0], row[1], "DIMENSION", row[2]], row[6]) for row in record["dimensions"] if row[6].strip()]
    groups: dict[tuple[str, str], list[tuple[Any, str]]] = {}
    for row, line in rows:
        groups.setdefault((row[3], row[1]), []).append((row, line))
    found = []
    for (place, layer), lines in groups.items():
        for own, text in _blocks(lines):
            handles = [row[0] for row in own if row[0]]
            anchor = {"kind": "drawing", "part": "texts", "place": place, "layer": layer,
                      **({"first": handles[0], "last": handles[-1]} if handles else {})}
            found.append({"anchor": anchor, "text": text, "source": {"texts": [row for row in own if row[2] != "DIMENSION"]}})
    return found


def _warnings(record: dict[str, Any]) -> list[str]:
    notices = record["notices"]
    parts = {_WARNED[item["why"]] for item in record["not_read"] if item["why"] in _WARNED}
    if any(block["external"] for block in record["blocks"]):
        parts.add("external_references")
    return [*(f"NOT_READ:{part}" for part in sorted(parts)), *(f"DRAWING_{code}:{notices[code]}" for code in _COUNTED if code in notices),
            *(["DRAWING_END_MISSING"] if "END_MISSING" in notices else []),
            *([f"DRAWING_CODE_PAGE_DOUBTFUL:{'/'.join(notices['CODE_PAGE_DOUBTFUL'])}"] if "CODE_PAGE_DOUBTFUL" in notices else [])]


def read_document(data: bytes) -> dict[str, Any]:
    record = read_drawing(data)
    passages = [*_names("layers", [layer["name"] for layer in record["layers"]]),
                *_names("blocks", [block["name"] for block in record["blocks"]]), *_words(record)]
    if passages:
        facts = {key: value for key, value in record.items() if key != "texts"}
        passages[0] = {**passages[0], "source": {**passages[0]["source"], "drawing": facts}}
    return {"title": None, "warnings": _warnings(record), "passages": passages}
