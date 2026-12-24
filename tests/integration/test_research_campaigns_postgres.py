# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 and desk fixtures are imported by name and requested as test parameters
"""A research campaign on existing goals, tasks and requests.

Uses the D1 fixture (PADOS_RC2_APPROVAL_BINDING_TEST_DATABASE_URL); every test is one rolled-back transaction.
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from pados.control import service as control_service
from pados.enterprise.classification import DataClassification
from pados.loop import service as loop_service
from pados.research_campaigns import service
from pados.research_campaigns.rules import COMPARE, FIND, REPORT
from pados.research_campaigns.service import CampaignCreate, CampaignEdit, StepAsk
from pados.work_kinds.registry import SUMMARY
from pados.work_management import goals, launch, request_runs
from pados.work_management.common import load_goal
from tests.integration.test_rc2_approval_binding_postgres import session  # noqa: F401
from tests.integration.test_work_management_postgres import Desk, desk, refused  # noqa: F401
from tests.work_kinds.test_work_kinds import Reader

HYPOTHESES = [{"key": "H1", "statement": "Compost keeps soil moist", "terms": "compost"}]
QUOTE = {"hypothesis": "H1", "document": "D1", "quote": "compost beds were wetter", "stance": "FOR", "passage": "",
         "note": ""}


class Researcher:
    def __init__(self, desk: Desk) -> None:
        self.session, self.project = desk.session, desk.project_id
        self.bind = request_runs.binder(self.project, level=lambda: DataClassification.INTERNAL, reader=Reader())
        self.goal = ""

    def create(self, **change: Any) -> dict[str, Any]:
        payload = {"question": "Does compost keep soil moist?", "criteria": ["Own trials only"], "hypotheses": HYPOTHESES,
                   "documents": [{"document_id": "a", "version": 2}], "budget_steps": "5", "enough_quotes": "1",
                   "language": "en", "idempotency_key": "c-1", **change}
        self.goal = service.create(self.session, self.project, CampaignCreate(**payload), self.bind)
        return self.view()

    def view(self) -> dict[str, Any]:
        return service.view(self.session, self.project, self.goal, model_ready=False)

    def confirm(self) -> None:
        goals.confirm_goal(self.session, self.project, self.goal, self.view()["content_hash"])

    def edit(self, **change: Any) -> dict[str, Any]:
        now = self.view()
        given = {key: value for key, value in now["dossier"].items() if key != "documents"}
        documents = [{"document_id": item["document_id"], "version": item["version"]}
                     for item in now["dossier"]["documents"]]
        service.edit(self.session, self.project, self.goal, CampaignEdit(
            **{**given, "documents": documents, "expected_revision": now["revision"], **change}), self.bind)
        return self.view()

    def step(self, kind: str, *, key: str = "", ready: bool = False) -> dict[str, Any]:
        return service.ask_step(self.session, self.project, self.goal, StepAsk(
            kind=kind, expected_revision=self.view()["revision"], idempotency_key=key or str(uuid4())),
            scope_version=0, model_ready=ready, bind=self.bind)

    def again(self, request_id: str) -> None:
        request_runs.propose(self.session, request_id)

    def decide(self, run: dict[str, Any], status: str = "APPROVED") -> None:
        control_service.decide_approval(self.session, run["approval"]["id"], version=run["approval"]["version"],
                                        status=status, reason="", idempotency_key=str(uuid4()))
        if status == "APPROVED":
            loop = request_runs.start(self.session, run["id"], settings=SimpleNamespace())["loop_id"]
            loop_service.cancel_loop(self.session, loop)  # over; a project has one unfinished run at a time


@pytest.fixture
def researcher(desk: Desk) -> Researcher:
    return Researcher(desk)


def test_a_campaign_is_a_goal_with_a_dossier_and_needs_no_table(researcher: Researcher) -> None:
    made = researcher.create(last_day=date(2027, 3, 1))
    assert (made["question"], made["criteria"], made["last_day"]) == (
        "Does compost keep soil moist?", ["Own trials only"], date(2027, 3, 1))
    assert (made["used"], made["budget"], made["confirmed"]) == (0, 5, False)
    assert made["dossier"]["documents"][0]["sha256"] == "a" * 64  # the exact version is bound
    assert researcher.create(last_day=date(2027, 3, 1))["goal_id"] == made["goal_id"]  # the same key
    assert [item["goal_id"] for item in service.list_campaigns(researcher.session, researcher.project)] == [made["goal_id"]]


def test_a_step_needs_the_confirmed_question_and_asks_for_its_own_approval(researcher: Researcher) -> None:
    researcher.create()
    refused("RESEARCH_QUESTION_NOT_CONFIRMED", lambda: researcher.step(FIND))
    researcher.confirm()
    run = researcher.step(FIND, key="s-1")
    assert run["state"] == "WAITING_APPROVAL" and run["loop_id"] is None
    assert researcher.step(FIND, key="s-1")["id"] == run["id"]
    refused("RESEARCH_STEP_KEY_CONFLICT", lambda: researcher.step(REPORT, key="s-1"))
    refused("RESEARCH_STEP_WAITS", lambda: researcher.step(FIND))
    researcher.decide(run)
    now = researcher.view()
    assert (now["used"], now["steps"][0]["state"], now["steps"][0]["request_id"]) == (1, "STARTED", run["id"])


def test_a_refused_step_costs_nothing_and_the_last_one_is_the_report(researcher: Researcher) -> None:
    researcher.create()
    researcher.confirm()
    researcher.decide(researcher.step(FIND), "REJECTED")
    assert researcher.view()["used"] == 0
    old = researcher.view()["steps"][0]["request_id"]
    refused("REQUEST_BELONGS_TO_RESEARCH", lambda: researcher.again(old))  # it would run past the budget
    for _ in range(4):
        researcher.decide(researcher.step(FIND))
    assert researcher.view()["refusals"][FIND] == "RESEARCH_LAST_STEP_IS_THE_REPORT"
    refused("RESEARCH_LAST_STEP_IS_THE_REPORT", lambda: researcher.step(FIND))
    researcher.decide(researcher.step(REPORT))
    refused("RESEARCH_BUDGET_USED", lambda: researcher.step(REPORT))


def test_evidence_is_the_persons_and_the_step_freezes_the_dossier_they_saw(researcher: Researcher) -> None:
    researcher.create()
    researcher.confirm()
    old = researcher.view()["revision"]
    refused("RESEARCH_NO_EVIDENCE_YET", lambda: researcher.step(COMPARE))
    now = researcher.edit(evidence=[QUOTE])
    assert now["judged"] == {"H1": 1} and now["refusals"][FIND] == "RESEARCH_ENOUGH_EVIDENCE"
    refused("TASK_CHANGED_SINCE_READ", lambda: service.ask_step(
        researcher.session, researcher.project, researcher.goal,
        StepAsk(kind=COMPARE, expected_revision=old, idempotency_key="x"), scope_version=0, model_ready=False,
        bind=researcher.bind))
    run = researcher.step(COMPARE)
    given = run["step"]["inputs"]
    assert given["evidence"] == [QUOTE] and given["criteria"] == "Own trials only"
    assert given["question"] == "Does compost keep soil moist?" and "discussion" not in given
    refused("RESEARCH_HYPOTHESIS_TWICE", lambda: researcher.edit(hypotheses=HYPOTHESES * 2))


def test_the_model_gets_judged_quotes_only_and_its_text_stays_a_draft(researcher: Researcher) -> None:
    researcher.create()
    researcher.confirm()
    researcher.edit(evidence=[QUOTE, {**QUOTE, "quote": "nobody judged this one", "stance": "OPEN"}])
    refused("LOCAL_MODEL_NOT_READY", lambda: researcher.step(SUMMARY))
    run = researcher.step(SUMMARY, ready=True)
    assert "[E1] (FOR H1) compost beds were wetter" in run["text"] and "nobody judged" not in run["text"]
    assert run["step"]["draft"] is True and "discussion" not in researcher.view()["dossier"]
    researcher.decide(run, "REJECTED")
    researcher.edit(evidence=[{**QUOTE, "quote": f"{number} {'x' * 250}"} for number in range(20)])
    long = researcher.step(SUMMARY, ready=True)["text"]
    assert len(long) <= request_runs.TEXT_MAX and "more quotes did not fit" in long


def test_a_changed_question_must_be_confirmed_again(researcher: Researcher) -> None:
    made = researcher.create()
    researcher.confirm()
    goals.edit_goal(researcher.session, researcher.project, researcher.goal, goals.GoalEdit(
        objective="Does compost raise yield?", desired_outcomes=["x"], success_criteria=["y"],
        expected_hash=researcher.view()["content_hash"]))
    refused("RESEARCH_QUESTION_NOT_CONFIRMED", lambda: researcher.step(FIND))
    researcher.confirm()
    assert researcher.step(FIND)["title"].endswith("Does compost raise yield?")
    assert researcher.view()["goal_id"] == made["goal_id"]


def test_criteria_that_no_step_could_take_are_refused_at_once(researcher: Researcher) -> None:
    refused("RESEARCH_CRITERIA_TOO_LONG", lambda: researcher.create(criteria=["x" * 290] * 4))


def test_an_ordinary_goal_is_no_campaign(desk: Desk) -> None:
    refused("RESEARCH_NOT_FOUND", lambda: service.view(desk.session, desk.project_id, desk.goal_id, model_ready=False))
    assert load_goal(desk.session, desk.project_id, desk.goal_id)
    assert desk.session.execute(text("SELECT count(*) FROM project_goal_events WHERE event_type = 'RESEARCH_STEP_ASKED' "
                                     "AND project_id = CAST(:p AS uuid)"), {"p": desk.project_id}).scalar_one() == 0


def test_a_draft_with_quotes_is_never_offered_to_another_computer(
        researcher: Researcher, monkeypatch: pytest.MonkeyPatch) -> None:
    """The level of the quoted documents is not known from the text, so no device may be named in the approval."""
    def notice(_session: object, settings: object, *_rest: object) -> str:
        return "" if settings is None else "\na device line"

    monkeypatch.setattr(launch, "device_notice", notice)
    researcher.create()
    researcher.confirm()
    researcher.edit(evidence=[QUOTE])
    run = researcher.step(SUMMARY, ready=True)
    assert "compost beds were wetter" in run["text"]
    assert "a device line" not in run["approval"]["proposal_summary"]
