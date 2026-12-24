# SPDX-License-Identifier: AGPL-3.0-only
"""The free text of a report, sentence by sentence.

A sentence may cite with ``[E1]`` or ``[E1, E3]``. It stays out of the report when it cites something that is not
usable evidence of this request, when it holds something that only looks like a citation, or when it uses a word that claims proof, novelty or significance, which nothing here
can show. The word list is a plain search, so it also catches a denial ("does not prove"); the person rewords it. A
sentence without a citation stays and is marked as having no source.
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Set
from dataclasses import dataclass
from enum import StrEnum

from pados.packs.research.evidence import one_line

CITATION = re.compile(r"(?<!\\)\[(E[0-9]{1,4}(?:\s*[,，、]\s*E[0-9]{1,4})*)\]")
# Anything else in brackets that a reader could take for a citation: [E9 ], [E1; E9], [see E9], an entity for a bracket.
_LOOKS_LIKE_ONE = re.compile(r"[\[［【〔][^\]］】〕]*(?<![A-Za-z])E\s*\d|&(lbrack|lsqb|#0*91|#x0*5b)\b", re.IGNORECASE)
_END = re.compile(r"(?<=[.!?])(?=\s)|(?<=[。！？])|\n+")
_CLAIMS = re.compile(
    r"\b(prov(e|es|ed|en|ing)|proofs?|novel|novelty|unprecedented|breakthrough|first[- ]ever|significan(t|tly|ce)|"
    r"conclusive(ly)?|undeniabl[ey])\b|證明|證實|首次|首創|前所未有|史無前例|突破性|顯著|無庸置疑|毫無疑問", re.IGNORECASE)


class Verdict(StrEnum):
    CITED = "CITED"
    NO_SOURCE = "NO_SOURCE"
    CITATION_WITHOUT_ANCHOR = "CITATION_WITHOUT_ANCHOR"
    CLAIMS_TOO_MUCH = "CLAIMS_TOO_MUCH"


@dataclass(frozen=True)
class Sentence:
    text: str
    citations: tuple[str, ...]
    verdict: Verdict

    @property
    def kept(self) -> bool:
        return self.verdict in {Verdict.CITED, Verdict.NO_SOURCE}


def citations_in(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(one for found in CITATION.finditer(text) for one in re.findall(r"E[0-9]+", found[1])))


def _sentences(text: str) -> Iterator[str]:
    """A citation that stands after the full stop belongs to the sentence before it."""
    current = ""
    for raw in _END.split(text):
        part = one_line(raw)
        if part and current and re.match(CITATION.pattern, part):
            found = re.match(CITATION.pattern, part)
            assert found is not None
            current, part = f"{current} {found[0]}", part[found.end():].strip()
        if part:
            if current:
                yield current
            current = part
    if current:
        yield current


def judge(text: str, usable: Set[str]) -> tuple[Sentence, ...]:
    found = []
    for sentence in _sentences(text):
        cited = citations_in(sentence)
        if not set(cited) <= usable or _LOOKS_LIKE_ONE.search(CITATION.sub("", sentence)):
            verdict = Verdict.CITATION_WITHOUT_ANCHOR
        elif _CLAIMS.search(sentence):
            verdict = Verdict.CLAIMS_TOO_MUCH
        else:
            verdict = Verdict.CITED if cited else Verdict.NO_SOURCE
        found.append(Sentence(sentence, cited, verdict))
    return tuple(found)
