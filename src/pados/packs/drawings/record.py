# SPDX-License-Identifier: AGPL-3.0-only
"""The record of an imported drawing as a kind of work gets it, and the parts list that follows from it."""
from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from pados.packs.drawings.shape import is_record
from pados.packs.drawings.texts import clean, visible
from pados.work_kinds.contract import Document, ToolInput, ToolRefused

SCHEMA = "pados.drawing/v3"
FORMAT = "DXF"
HANDLES = 20  # of one line in a table or file for people; the record and result.json have all
QUANTITIES = ("model", "paper", "model_hidden", "paper_hidden")  # hidden: of these, on layers that are off or frozen
# What the file itself keeps from being read in full. What PADOS does not read by design is listed and does not count here.
INCOMPLETE = frozenset({"END_MISSING", "TEXT_DAMAGED", "TEXT_CUT", "CODE_PAGE_UNKNOWN", "COORDINATES_NOT_USABLE", "BLOCKS_ENDLESS"})


@dataclass(frozen=True)
class Read:
    document: Document
    facts: Mapping[str, Any]
    texts: tuple[tuple[str, ...], ...]  # handle, layer, type, place, tag, text, HIDDEN or empty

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
    if not is_record(sources) or sources[0]["drawing"]["schema"] != SCHEMA:
        raise ToolRefused("WORK_DOCUMENT_IMPORT_AGAIN", document.title[:80])
    texts = tuple(tuple(row) for source in sources for row in source["texts"])
    document = replace(document, title=visible(clean(document.title)), file_name=visible(clean(document.file_name)))
    return Read(document, sources[0]["drawing"], texts)


Counted = dict[str, int]


@dataclass
class Part:
    """One line of the parts list: a block with the same attributes, wherever it stands. None: it can not be counted."""

    block: str
    attributes: tuple[tuple[str, str], ...]
    hidden_attributes: tuple[str, ...]
    origins: tuple[str, ...]  # beside the attributes: OWN or CONSTANT when a tag has both, otherwise empty
    numbers: dict[str, int | None] = field(default_factory=lambda: dict.fromkeys(QUANTITIES, 0))
    references: int = 0
    places: Counted = field(default_factory=dict)  # place -> how many are written there; the same for the layers
    layers: Counted = field(default_factory=dict)
    handles: list[str] = field(default_factory=list)


def _sum(one: int | None, other: int | None) -> int | None:
    return None if one is None or other is None else one + other


def _more(known: Counted, new: Iterable[tuple[str, int]]) -> Counted:
    found = Counter(known)
    for name, count in new:
        found[name] += count
    return dict(found)


def parts(facts: Mapping[str, Any], name: str = "parts") -> list[Part]:
    """The parts, or with ``leader_blocks`` the blocks that leaders show, which are no parts."""
    found: dict[tuple[Any, ...], Part] = {}
    for item in facts[name]:
        attributes, hidden = tuple((pair[0], pair[1]) for pair in item["attributes"]), tuple(item["hidden_attributes"])
        origins = tuple("".join(pair[2:]) for pair in item["attributes"])
        part = found.setdefault((item["block"].upper(), attributes, hidden, origins), Part(item["block"], attributes, hidden, origins))
        part.numbers = {number: _sum(part.numbers[number], item[number]) for number in QUANTITIES}
        part.references += item["references"]
        part.places, part.layers = _more(part.places, [(item["place"], item["count"])]), _more(part.layers, item["layers"])
        part.handles += item["handles"]
    return sorted(found.values(), key=lambda part: (part.block.upper(), part.attributes, part.hidden_attributes, part.origins))


def spots(counted: Counted, said: Callable[[str], str] = str, always: bool = False) -> str:
    """``A (3), B (1)``: how many stand in each, when it is more than one."""
    return ", ".join(f"{said(name)} ({counted[name]})" if always or len(counted) > 1 else said(name) for name in sorted(counted))


def shown(value: float | None) -> str:
    """Ten digits: enough for any drawing, and no 37.499999999999996."""
    return "" if value is None else format(value, ".10g")


def data_file(record: Mapping[str, Any]) -> bytes:
    """JSON with one line for each part of the record: a drawing has too many rows for one line each value."""
    lines = (f"{json.dumps(key)}: {json.dumps(record[key], ensure_ascii=False, sort_keys=True, allow_nan=False)}" for key in sorted(record))
    return ("{\n" + ",\n".join(lines) + "\n}\n").encode("utf-8")
