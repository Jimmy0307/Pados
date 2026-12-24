# SPDX-License-Identifier: AGPL-3.0-only
"""The budget and the stop rules of a campaign."""
from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from pados.research_campaigns.rules import COMPARE, EVIDENCE, FIND, REPORT, STEPS, Standing, refusal
from pados.work_kinds.registry import SUMMARY, work_kind

TODAY = date(2027, 1, 5)
DOSSIER = {"hypotheses": [{"key": "H1"}, {"key": "H2"}], "budget_steps": "5", "enough_quotes": "1",
           "evidence": [{"hypothesis": "H1", "stance": "FOR"}, {"hypothesis": "H2", "stance": "OPEN"}]}
OPEN = Standing(confirmed=True, closed=False, last_day=TODAY, used=0, waiting=False, model_ready=True, dossier=DOSSIER)


def test_every_step_is_a_kind_of_work_and_can_be_asked_for() -> None:
    assert all(work_kind(kind) for kind in STEPS)
    assert [refusal(kind, OPEN, TODAY) for kind in STEPS] == [None] * 5


@pytest.mark.parametrize(("change", "find", "report"), [
    ({"closed": True}, "GOAL_IS_CLOSED", "GOAL_IS_CLOSED"),
    ({"confirmed": False}, "RESEARCH_QUESTION_NOT_CONFIRMED", "RESEARCH_QUESTION_NOT_CONFIRMED"),
    ({"waiting": True}, "RESEARCH_STEP_WAITS", "RESEARCH_STEP_WAITS"),
    ({"used": 5}, "RESEARCH_BUDGET_USED", "RESEARCH_BUDGET_USED"),
    ({"used": 4}, "RESEARCH_LAST_STEP_IS_THE_REPORT", None),
    ({"last_day": date(2027, 1, 4)}, "RESEARCH_TIME_OVER", None)])
def test_the_report_stays_possible_longest(change: dict[str, Any], find: str, report: str | None) -> None:
    standing = replace(OPEN, **change)
    assert (refusal(FIND, standing, TODAY), refusal(REPORT, standing, TODAY)) == (find, report)


def test_with_enough_judged_quotes_the_search_stops() -> None:
    judged = [{**DOSSIER["evidence"][0]}, {"hypothesis": "H2", "stance": "AGAINST"}]  # type: ignore[dict-item]
    standing = replace(OPEN, dossier={**DOSSIER, "evidence": judged})
    assert refusal(FIND, standing, TODAY) == "RESEARCH_ENOUGH_EVIDENCE" and refusal(COMPARE, standing, TODAY) is None


def test_without_evidence_there_is_nothing_to_check_or_to_draft_from() -> None:
    standing = replace(OPEN, dossier={**DOSSIER, "evidence": []}, model_ready=False)
    assert refusal(EVIDENCE, standing, TODAY) == "RESEARCH_NO_EVIDENCE_YET" and refusal(FIND, standing, TODAY) is None
    assert refusal(SUMMARY, replace(OPEN, model_ready=False), TODAY) == "LOCAL_MODEL_NOT_READY"
