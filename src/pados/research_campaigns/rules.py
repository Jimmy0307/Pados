# SPDX-License-Identifier: AGPL-3.0-only
"""Which step of a campaign may be asked for: its budget and stop rules. Pure."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from pados.work_kinds.registry import SUMMARY

FIND, EVIDENCE, COMPARE, REPORT = ("RESEARCH_FIND_PASSAGES", "RESEARCH_EVIDENCE_TABLE", "RESEARCH_COMPARISON",
                                   "RESEARCH_REPORT")
STEPS = (FIND, EVIDENCE, COMPARE, SUMMARY, REPORT)
_NEED_EVIDENCE = frozenset({EVIDENCE, COMPARE, SUMMARY})
STEPS_DEFAULT, QUOTES_DEFAULT = 10, 2


@dataclass(frozen=True)
class Standing:
    confirmed: bool  # the person confirmed the question as it stands
    closed: bool
    last_day: date | None
    used: int
    waiting: bool  # a step waits for its approval or its start
    model_ready: bool
    dossier: Mapping[str, Any]

    @property
    def budget(self) -> int:
        return int(self.dossier.get("budget_steps") or STEPS_DEFAULT)

    @property
    def enough(self) -> int:
        return int(self.dossier.get("enough_quotes") or QUOTES_DEFAULT)


def judged(evidence: Sequence[Mapping[str, str]], hypothesis: str) -> int:
    """Quotes the person judged for or against. Whether each is really in its document is checked by the step."""
    return sum(row["hypothesis"] == hypothesis and row["stance"] in {"FOR", "AGAINST"} for row in evidence)


def enough_evidence(standing: Standing) -> bool:
    evidence = standing.dossier.get("evidence") or []
    return all(judged(evidence, row["key"]) >= standing.enough for row in standing.dossier["hypotheses"])


def refusal(kind: str, standing: Standing, today: date) -> str | None:
    """Why this step can not be asked for now; None when it can. The report stays possible longest."""
    if standing.closed:
        return "GOAL_IS_CLOSED"
    if not standing.confirmed:
        return "RESEARCH_QUESTION_NOT_CONFIRMED"
    if standing.waiting:
        return "RESEARCH_STEP_WAITS"
    if standing.used >= standing.budget:
        return "RESEARCH_BUDGET_USED"
    if kind != REPORT and standing.last_day is not None and today > standing.last_day:
        return "RESEARCH_TIME_OVER"
    if kind != REPORT and standing.used == standing.budget - 1:
        return "RESEARCH_LAST_STEP_IS_THE_REPORT"
    if kind in _NEED_EVIDENCE and not standing.dossier.get("evidence"):
        return "RESEARCH_NO_EVIDENCE_YET"
    if kind == FIND and enough_evidence(standing):
        return "RESEARCH_ENOUGH_EVIDENCE"
    return "LOCAL_MODEL_NOT_READY" if kind == SUMMARY and not standing.model_ready else None
