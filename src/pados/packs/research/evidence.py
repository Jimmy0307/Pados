# SPDX-License-Identifier: AGPL-3.0-only
"""The person's evidence rows, checked against the exact document versions of the request.

A row is evidence only when its quote stands in the named document, letter for letter apart from white space (a PDF
breaks lines anywhere). It then gets an anchor: document, version, place, and the digests of the file and the passage.
A row without an anchor is kept and named, and is never counted or cited.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from pados.work_kinds.contract import Document, Passage, ToolInput, ToolRefused

QUOTE_MIN = 6  # letters; a shorter quote is found almost anywhere
_SPACE = re.compile(r"\s+")


class Stance(StrEnum):
    """What the person says the quote means for the hypothesis. No code and no model fills this in."""

    FOR = "FOR"
    AGAINST = "AGAINST"
    NEITHER = "NEITHER"
    OPEN = "OPEN"  # not judged yet


class Check(StrEnum):
    FOUND = "FOUND"
    QUOTE_NOT_FOUND = "QUOTE_NOT_FOUND"
    QUOTE_TOO_SHORT = "QUOTE_TOO_SHORT"
    DOCUMENT_NOT_CHOSEN = "DOCUMENT_NOT_CHOSEN"
    HYPOTHESIS_NOT_WRITTEN = "HYPOTHESIS_NOT_WRITTEN"


@dataclass(frozen=True)
class Hypothesis:
    key: str
    statement: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class Anchor:
    document_id: str
    version: int
    title: str
    file_name: str
    file_sha256: str
    passage: int
    place: str
    passage_sha256: str


@dataclass(frozen=True)
class Item:
    evidence_id: str
    hypothesis: str
    stance: Stance
    quote: str
    note: str
    check: Check
    anchor: Anchor | None

    @property
    def usable(self) -> bool:
        """It may be counted and cited: the quote is there and a person has judged it."""
        return self.anchor is not None and self.stance is not Stance.OPEN

    def record(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Dossier:
    question: str
    criteria: str
    hypotheses: tuple[Hypothesis, ...]
    documents: tuple[Document, ...]
    items: tuple[Item, ...]

    @property
    def usable(self) -> tuple[Item, ...]:
        return tuple(item for item in self.items if item.usable)

    @property
    def settled(self) -> bool:
        """Every row has its anchor and its judgement."""
        return bool(self.items) and len(self.usable) == len(self.items)

    def about(self, hypothesis: str, stance: Stance) -> tuple[Item, ...]:
        return tuple(item for item in self.usable if item.hypothesis == hypothesis and item.stance is stance)


def one_line(value: object) -> str:
    return " ".join(str(value or "").split())


def _bare(value: str) -> str:
    return _SPACE.sub("", value)


def place_of(passage: Passage) -> str:
    anchor = passage.anchor
    kind = anchor.get("kind")
    if kind == "page":
        return f"page {anchor['page']}"
    if kind == "cells":
        return f"{anchor['sheet']}!{anchor['range']}" if anchor.get("sheet") else str(anchor["range"])
    if kind == "json":
        return str(anchor["path"])
    first, last = ("line_start", "line_end") if kind == "lines" else ("block_start", "block_end")
    return f"{'lines' if kind == 'lines' else 'blocks'} {anchor[first]}-{anchor[last]}"


def anchor_of(document: Document, passage: Passage) -> Anchor:
    return Anchor(document.document_id, document.version, document.title, document.file_name, document.sha256,
                  passage.number, place_of(passage), hashlib.sha256(passage.text.encode("utf-8")).hexdigest())


def _find(document: Document, quote: str, wanted: str) -> Passage | None:
    bare = _bare(quote)
    return next((passage for passage in document.passages
                 if (not wanted or str(passage.number) == wanted) and bare in _bare(passage.text)), None)


def _item(number: int, row: Mapping[str, str], documents: Sequence[Document], known: set[str]) -> Item:
    quote, place = one_line(row.get("quote")), int(row["document"].removeprefix("D")) - 1
    check, anchor = Check.QUOTE_NOT_FOUND, None
    if row["hypothesis"] not in known:
        check = Check.HYPOTHESIS_NOT_WRITTEN
    elif not 0 <= place < len(documents):
        check = Check.DOCUMENT_NOT_CHOSEN
    elif len(_bare(quote)) < QUOTE_MIN:
        check = Check.QUOTE_TOO_SHORT
    elif passage := _find(documents[place], quote, one_line(row.get("passage"))):
        check, anchor = Check.FOUND, anchor_of(documents[place], passage)
    return Item(f"E{number}", row["hypothesis"], Stance(row["stance"]), quote, one_line(row.get("note")), check, anchor)


def read_hypotheses(given: ToolInput) -> tuple[Hypothesis, ...]:
    rows = given.values.get("hypotheses") or []
    found = tuple(Hypothesis(row["key"], one_line(row["statement"]),
                             tuple(term for raw in re.split(r"[,，、;；\n]", row.get("terms", "")) if (term := one_line(raw))))
                  for row in rows)
    if not found:
        raise ToolRefused("WORK_INPUT_MISSING")
    if len({item.key for item in found}) != len(found):
        raise ToolRefused("RESEARCH_HYPOTHESIS_TWICE")
    return found


def read_dossier(given: ToolInput) -> Dossier:
    hypotheses, documents = read_hypotheses(given), given.documents.get("documents", ())
    if not documents:
        raise ToolRefused("WORK_INPUT_MISSING")
    known = {item.key for item in hypotheses}
    items = tuple(_item(number, row, documents, known)
                  for number, row in enumerate(given.values.get("evidence") or [], start=1))
    return Dossier(one_line(given.values.get("question")), str(given.values.get("criteria") or "").strip(), hypotheses,
                   documents, items)
