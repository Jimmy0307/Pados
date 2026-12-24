# SPDX-License-Identifier: AGPL-3.0-only
"""The hypotheses side by side with what was collected for and against them, and what is missing.

It counts quotes; it does not weigh them and gives no verdict.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from pados.packs.research.evidence import Dossier, Item, Stance


class Sides(StrEnum):
    NONE = "NONE"
    ONLY_FOR = "ONLY_FOR"
    ONLY_AGAINST = "ONLY_AGAINST"
    BOTH = "BOTH"


class GapCode(StrEnum):
    NO_EVIDENCE = "NO_EVIDENCE"
    NOTHING_AGAINST = "NOTHING_AGAINST"
    NOTHING_FOR = "NOTHING_FOR"
    ONE_DOCUMENT = "ONE_DOCUMENT"
    TOO_FEW = "TOO_FEW"
    NOT_JUDGED = "NOT_JUDGED"
    NO_ANCHOR = "NO_ANCHOR"
    DOCUMENT_NOT_USED = "DOCUMENT_NOT_USED"


@dataclass(frozen=True)
class Gap:
    code: GapCode
    about: str  # H1, E3 or D2


@dataclass(frozen=True)
class Row:
    hypothesis: str
    statement: str
    supporting: tuple[str, ...]  # evidence ids
    against: tuple[str, ...]
    neither: tuple[str, ...]
    documents: int
    sides: Sides


@dataclass(frozen=True)
class Comparison:
    rows: tuple[Row, ...]
    gaps: tuple[Gap, ...]

    def record(self) -> dict[str, Any]:
        return asdict(self)


def _ids(items: tuple[Item, ...]) -> tuple[str, ...]:
    return tuple(item.evidence_id for item in items)


def _sides(supporting: bool, against: bool) -> Sides:
    if supporting and against:
        return Sides.BOTH
    return Sides.ONLY_FOR if supporting else Sides.ONLY_AGAINST if against else Sides.NONE


def _gaps_of(row: Row, enough: int) -> list[Gap]:
    if row.sides is Sides.NONE:
        return [Gap(GapCode.NO_EVIDENCE, row.hypothesis)]
    one_sided = {Sides.ONLY_FOR: GapCode.NOTHING_AGAINST, Sides.ONLY_AGAINST: GapCode.NOTHING_FOR}.get(row.sides)
    found = [Gap(one_sided, row.hypothesis)] if one_sided else []
    if row.documents == 1:
        found.append(Gap(GapCode.ONE_DOCUMENT, row.hypothesis))
    if len(row.supporting) + len(row.against) < enough:
        found.append(Gap(GapCode.TOO_FEW, row.hypothesis))
    return found


def compare(dossier: Dossier, enough: int) -> Comparison:
    rows = []
    for hypothesis in dossier.hypotheses:
        supporting, against, neither = (dossier.about(hypothesis.key, stance)
                                        for stance in (Stance.FOR, Stance.AGAINST, Stance.NEITHER))
        used = {item.anchor.document_id for item in (*supporting, *against) if item.anchor}
        rows.append(Row(hypothesis.key, hypothesis.statement, _ids(supporting), _ids(against), _ids(neither), len(used),
                        _sides(bool(supporting), bool(against))))
    gaps = [gap for row in rows for gap in _gaps_of(row, enough)]
    gaps += [Gap(GapCode.NO_ANCHOR if item.anchor is None else GapCode.NOT_JUDGED, item.evidence_id)
             for item in dossier.items if not item.usable]
    cited = {item.anchor.document_id for item in dossier.usable if item.anchor}
    gaps += [Gap(GapCode.DOCUMENT_NOT_USED, f"D{number}") for number, document in enumerate(dossier.documents, start=1)
             if document.document_id not in cited]
    return Comparison(tuple(rows), tuple(gaps))
