# SPDX-License-Identifier: AGPL-3.0-only
"""Passages that hold the search terms of a hypothesis. A list to read, not evidence: no stance is suggested."""
from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from pados.packs.research.evidence import Anchor, Hypothesis, anchor_of, one_line
from pados.work_kinds.contract import Document

PER_DOCUMENT = 3  # of one hypothesis
QUOTE_MAX = 300
_SENTENCE = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])|\n{2,}")


@dataclass(frozen=True)
class Found:
    hypothesis: str
    document: str  # D1, D2 ... in the order of the request
    quote: str
    terms: tuple[str, ...]
    anchor: Anchor

    def record(self) -> dict[str, Any]:
        return asdict(self)


def _quote(sentence: str, terms: Sequence[str]) -> str:
    """At most ``QUOTE_MAX`` characters of the sentence, from a little before its first term."""
    if len(sentence) <= QUOTE_MAX:
        return sentence
    first = min(sentence.casefold().find(term.casefold()) for term in terms)
    start = max(0, min(first - 40, len(sentence) - QUOTE_MAX))
    return sentence[start:start + QUOTE_MAX].strip()


def _hits(document: Document, terms: Sequence[str]) -> Iterator[tuple[int, int, str, tuple[str, ...], Anchor]]:
    order = 0
    for passage in document.passages:
        for raw in _SENTENCE.split(passage.text):
            sentence = one_line(raw)
            held = tuple(term for term in terms if term.casefold() in sentence.casefold())
            if held:
                order += 1
                yield -len(held), order, _quote(sentence, held), held, anchor_of(document, passage)


def find(hypotheses: Sequence[Hypothesis], documents: Sequence[Document]) -> tuple[Found, ...]:
    """For each hypothesis and document the sentences with the most different terms, in the order of the text."""
    found: list[Found] = []
    for hypothesis in hypotheses:
        for number, document in enumerate(documents, start=1):
            best = sorted(_hits(document, hypothesis.terms), key=lambda hit: hit[:2])[:PER_DOCUMENT] if hypothesis.terms else []
            found += [Found(hypothesis.key, f"D{number}", quote, held, anchor)
                      for _, _, quote, held, anchor in sorted(best, key=lambda hit: hit[1])]
    return tuple(found)
