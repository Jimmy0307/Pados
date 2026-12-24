# SPDX-License-Identifier: AGPL-3.0-only
"""The record of an imported drawing as a kind of work gets it, and the parts list that follows from it."""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pados.work_kinds.contract import Document, ToolInput, ToolRefused

SCHEMA = "pados.drawing/v1"
FORMAT = "DXF"
HANDLES = 20
# What the file itself keeps from being read in full. What PADOS does not read by design is listed and does not count here.
INCOMPLETE = frozenset({"END_MISSING", "TEXT_DAMAGED", "TEXT_CUT", "CODE_PAGE_UNKNOWN", "COORDINATES_NOT_USABLE", "BLOCKS_ENDLESS"})


@dataclass(frozen=True)
class Read:
    document: Document
    facts: Mapping[str, Any]
    texts: tuple[tuple[str, ...], ...]  # handle, layer, type, place, tag, text

    @property
    def source(self) -> dict[str, Any]:
        item = self.document
        return {"title": item.title, "file_name": item.file_name, "version": item.version, "sha256": item.sha256}

    @property
    def incomplete(self) -> bool:
        return bool(INCOMPLETE & set(self.facts["notices"]))


def drawing(given: ToolInput, name: str) -> Read:
    documents = given.documents.get(name, ())
    if len(documents) != 1:
        raise ToolRefused("WORK_INPUT_MISSING", name)
    document = documents[0]
    sources = [passage.source for passage in document.passages]
    if not sources or not all(isinstance(source, dict) for source in sources) or sources[0].get("drawing", {}).get("schema") != SCHEMA:
        raise ToolRefused("WORK_DOCUMENT_IMPORT_AGAIN", document.title[:80])
    texts = tuple(tuple(str(cell) for cell in row) for source in sources for row in source["texts"])
    return Read(document, sources[0]["drawing"], texts)


@dataclass
class Part:
    """One line of the parts list: a block with the same attributes, wherever it stands. None: it can not be counted."""

    block: str
    attributes: tuple[tuple[str, str], ...]
    model: int | None = 0
    paper: int | None = 0
    references: int = 0
    places: list[str] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    handles: list[str] = field(default_factory=list)


def _sum(one: int | None, other: int | None) -> int | None:
    return None if one is None or other is None else one + other


def _more(known: list[str], new: Iterable[str]) -> list[str]:
    return list(dict.fromkeys([*known, *new]))


def parts(facts: Mapping[str, Any]) -> list[Part]:
    found: dict[tuple[str, tuple[tuple[str, str], ...]], Part] = {}
    for item in facts["parts"]:
        attributes = tuple((str(tag), str(text)) for tag, text in item["attributes"])
        part = found.setdefault((item["block"].upper(), attributes), Part(item["block"], attributes))
        part.model, part.paper = _sum(part.model, item["model"]), _sum(part.paper, item["paper"])
        part.references += item["references"]
        part.places, part.layers = _more(part.places, [item["place"]]), _more(part.layers, item["layers"])
        part.handles = _more(part.handles, item["handles"])[:HANDLES]
    return sorted(found.values(), key=lambda part: (part.block.upper(), part.attributes))


def shown(value: float | None) -> str:
    """Ten digits: enough for any drawing, and no 37.499999999999996."""
    return "" if value is None else format(value, ".10g")


def data_file(record: Mapping[str, Any]) -> bytes:
    """JSON with one line for each part of the record: a drawing has too many rows for one line each value."""
    lines = (f"{json.dumps(key)}: {json.dumps(record[key], ensure_ascii=False, sort_keys=True, allow_nan=False)}" for key in sorted(record))
    return ("{\n" + ",\n".join(lines) + "\n}\n").encode("utf-8")
