# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""Text search over projects, whole-project progress, quiet projects, the person's order, date conflicts between projects,
and the page where each decision is answered, on PostgreSQL (rolled back)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.enterprise.classification import DataClassification
from pados.memory import service as memory_service
from pados.memory_desk import changes
from pados.project_knowledge.errors import KnowledgeError
from pados.work_management import portfolio, request_runs, text_search, today
from pados.work_management.common import load_goal
from pados.work_management.decisions import decision_queue
from pados.work_management.planning import GoalSchedule, schedule_goal
from pados.work_management.planning_routes import register_planning_routes
from tests.integration.test_rc2_approval_binding_postgres import session  # noqa: F401
from tests.integration.test_work_management_postgres import Desk, desk, refused  # noqa: F401
from tests.integration.test_workspace_planning_postgres import another, beside, link, name_of, plan_task, report

TODAY = datetime.now(UTC).date()


def view(desk: Desk) -> dict[str, Any]:
    return today.today_view(desk.session, None, TODAY)


def entry(page: dict[str, Any], desk: Desk) -> dict[str, Any]:
    return next(row for row in page["portfolio"] if row["id"] == desk.project_id)


# --- progress of a whole project --------------------------------------------------------------------------------------
def test_a_project_counts_its_open_and_its_reached_goals_and_not_a_task_with_subtasks_twice(desk: Desk) -> None:
    parent = desk.add("Parent", kind=None)
    first, _ = desk.add("One", parent=parent, kind=None), desk.add("Two", parent=parent, kind=None)
    report(desk, first)
    other = beside(desk, "Another goal")
    report(other, other.add("Three", kind=None))
    found = entry(view(desk), desk)
    assert (found["tasks_done"], found["tasks_total"], found["goals_open"], found["goals_reached"]) == (2, 3, 2, 0)
    own = portfolio.project_progress(desk.session, desk.project_id, TODAY)
    assert own["project"] == found and {(row["done"], row["total"]) for row in own["goals"]} == {(1, 2), (1, 1)}
    # A reached goal is closed and still counts; a goal that was given up does not.
    other.confirm()
    desk.session.execute(text("UPDATE project_goals SET status = 'ACHIEVED' WHERE id = CAST(:g AS uuid)"), {"g": other.goal_id})
    found = entry(view(desk), desk)
    assert (found["tasks_done"], found["tasks_total"], found["goals_open"], found["goals_reached"]) == (2, 3, 1, 1)
    assert load_goal(desk.session, desk.project_id, other.goal_id).closed


def test_a_project_without_goals_is_on_the_page_and_goes_quiet_after_the_days_the_page_names(desk: Desk, tmp_path: Path) -> None:
    project = memory_service.bootstrap_project(desk.session, name=f"Empty-{uuid4()}", root_path=tmp_path)
    empty = Desk(desk.session, project)  # no goal
    fresh = entry(view(desk), empty)
    assert (fresh["quiet"], fresh["goals_open"], fresh["tasks_total"]) == (False, 0, 0)
    desk.session.execute(text("DELETE FROM control_sync_events WHERE project_id = CAST(:p AS uuid)"), {"p": project})
    desk.session.execute(text("UPDATE projects SET created_at = now() - make_interval(days => :d) WHERE id = CAST(:p AS uuid)"),
                         {"p": project, "d": portfolio.QUIET_DAYS})
    page = view(desk)
    assert entry(page, empty)["quiet"] and entry(page, empty)["quiet_for_days"] == page["quiet_days"] == portfolio.QUIET_DAYS
    assert entry(page, desk)["quiet"] is False


# --- the order of the person ------------------------------------------------------------------------------------------
def test_the_persons_order_is_kept_and_settles_ties_and_an_older_page_does_not_overwrite_it(desk: Desk, tmp_path: Path) -> None:
    other = another(desk, tmp_path, "AAA first by name")
    desk.add("Mine", kind=None), other.add("Theirs", kind=None)

    def order() -> list[str]:
        return [row["id"] for row in view(desk)["portfolio"]]

    before = order()
    wanted = [desk.project_id, other.project_id, *(item for item in before if item not in {desk.project_id, other.project_id})]
    portfolio.set_order(desk.session, portfolio.ProjectOrder(order=wanted, expected=before))
    assert order() == wanted
    ready = [item["project_id"] for item in view(desk)["suggested"] if item.get("project_id") in wanted[:2]]
    assert ready == wanted[:2]
    refused("PROJECT_ORDER_CHANGED_SINCE_READ", lambda: portfolio.set_order(
        desk.session, portfolio.ProjectOrder(order=before, expected=before)))
    refused("PROJECT_ORDER_INCOMPLETE", lambda: portfolio.set_order(
        desk.session, portfolio.ProjectOrder(order=wanted[1:], expected=wanted)))
    refused("PROJECT_ORDER_INCOMPLETE", lambda: portfolio.set_order(
        desk.session, portfolio.ProjectOrder(order=[wanted[0], *wanted[:-1]], expected=wanted)))
    # A new project has no place yet: it follows the others.
    new = another(desk, tmp_path, "AAAA newer")
    assert order() == [*wanted, new.project_id]


# --- dates that collide between projects ------------------------------------------------------------------------------
def test_conflicts_between_projects_and_a_withheld_item_tells_no_name_and_no_date(desk: Desk, tmp_path: Path) -> None:
    hidden = another(desk, tmp_path, "Hidden", level="restricted")
    task, needed = desk.add("Publish", kind=None), hidden.add("Secret step", kind=None)
    plan_task(desk, task, due_date=TODAY + timedelta(days=3))
    plan_task(hidden, needed, due_date=TODAY + timedelta(days=5))
    link(desk, hidden, task, needed)
    (early,) = [row for row in view(desk)["conflicts"]["too_early"] if row["project_id"] == desk.project_id]
    assert (early["title"], early["task_id"]) == ("Publish", task)
    assert early["other"] == {"withheld": True, "title": None, "project_name": None, "due_date": None}
    report(hidden, needed)
    assert not [row for row in view(desk)["conflicts"]["too_early"] if row["project_id"] == desk.project_id]


def test_a_day_on_which_two_projects_are_due_is_named_and_one_project_alone_is_none(desk: Desk, tmp_path: Path) -> None:
    other, day = another(desk, tmp_path), TODAY + timedelta(days=9)
    first, second = desk.add("A", kind=None), desk.add("B", kind=None)
    plan_task(desk, first, due_date=day), plan_task(desk, second, due_date=day)

    def of_day() -> list[dict[str, Any]]:
        return [row for row in view(desk)["conflicts"]["same_day"] if row["date"] == day]

    assert of_day() == []
    schedule_goal(other.session, other.project_id, other.goal_id, GoalSchedule(due_date=day, expected_revision=0))
    (found,) = of_day()
    by_project = {desk.project_id: ["A", "B"], other.project_id: ["Goal of Second"]}
    order = [str(row["id"]) for row in portfolio.active_projects(desk.session) if str(row["id"]) in by_project]  # by name: the
    assert [item["title"] for item in found["items"]] == [title for one in order for title in by_project[one]]  # server's collation
    report(desk, first), report(desk, second)
    assert of_day() == []


# --- where a decision is answered -------------------------------------------------------------------------------------
def test_a_proposed_decision_leads_to_the_memory_that_answers_it(desk: Desk) -> None:
    proposed = changes.propose_decision(desk.session, desk.project_id, changes.DecisionProposal(
        question="Which store?", decision="PostgreSQL", reason="one authority"))
    (item,) = decision_queue(desk.session, None, desk.project_id)["items"]
    assert item["where"] == "MEMORY_PAGE" and "commands" not in item
    assert item["evidence"] == {"proposal": "PostgreSQL", "reason": "one authority"}
    assert desk.session.execute(text("SELECT source_uri FROM memory_records WHERE id = CAST(:m AS uuid)"),
                                {"m": item["memory_id"]}).scalar_one() == f"decision:{proposed}"
    changes.answer_decision(desk.session, desk.project_id, proposed, changes.Answer(approve=True, reason="agreed"), actor="t")
    assert decision_queue(desk.session, None, desk.project_id)["items"] == []


def test_a_gate_that_nothing_can_answer_is_a_record_and_no_waiting_decision(desk: Desk) -> None:
    desk.confirm()
    desk.session.execute(text("""
        INSERT INTO project_human_gates(project_id, project_goal_id, project_goal_version, gate_type, status, required_action,
          requested_by, approval_scope_hash, idempotency_key)
        VALUES (CAST(:p AS uuid), CAST(:g AS uuid), 1, 'SCOPE_EXPANSION', 'OPEN', 'Widen the scope?', 'test', repeat('a', 64), :k)"""),
        {"g": desk.goal_id, "p": desk.project_id, "k": str(uuid4())})
    (gate,) = decision_queue(desk.session, None, desk.project_id)["items"]
    assert (gate["where"], gate["title"]) == ("NO_PAGE", "Widen the scope?")
    assert not [item for item in view(desk)["decisions"] if item["project_id"] == desk.project_id]


def test_a_request_that_belongs_to_a_goal_names_it(desk: Desk) -> None:
    desk.confirm()
    desk.add("Check links")
    desk.submit()
    request = desk.session.execute(text("SELECT id::text FROM control_work_requests WHERE project_id = CAST(:p AS uuid)"),
                                   {"p": desk.project_id}).scalar_one()
    found = request_runs.view(desk.session, request)
    assert (found["state"], found["goal_id"]) == ("NOT_RUNNABLE", desk.goal_id)


# --- text inside documents and memories -------------------------------------------------------------------------------
@dataclass
class Passages:
    """Stands for project knowledge, which has its own tests: notes what it was asked and gives one passage a project."""

    fails: str | None = None
    asked: list[tuple[str, DataClassification]] = field(default_factory=list)

    def find_titles(self, project_ids: list[str], patterns: list[str], limit: int) -> list[dict[str, Any]]:
        return []

    def search(self, project_id: str, query: str, *, ceiling: DataClassification, limit: int) -> dict[str, Any]:
        self.asked.append((project_id, ceiling))
        if self.fails:
            raise KnowledgeError(self.fails)
        return {"withheld_documents": 1, "results": [
            {"evidence_id": f"e-{project_id}", "document_id": "d", "title": "Guide", "quote": "x" * 400, "anchor_label": "p. 2",
             "version": 1, "classification": "INTERNAL", "score": 0.5, "keyword_score": 1.0}]}


def remember(desk: Desk, title: str, words: str) -> str:
    return changes.add_note(desk.session, desk.project_id, changes.NewNote(title=title, text=words, idempotency_key=str(uuid4())), actor="t")


@pytest.fixture
def ask(desk: Desk) -> Any:
    @contextmanager
    def scope() -> Iterator[Session]:
        with desk.session.begin_nested():
            yield desk.session

    def _ask(knowledge: Any, query: str, project: str | None, ceiling: str = "RESTRICTED") -> dict[str, Any]:
        return text_search.search_text(scope, knowledge, query, project, DataClassification(ceiling))

    return _ask


def test_words_inside_a_memory_and_a_document_are_found_with_their_project_and_level(desk: Desk, ask: Any) -> None:
    remember(desk, "Printer", "The paper is stored beside the blue cabinet.")
    knowledge = Passages()
    found = ask(knowledge, "cabinet", desk.project_id)
    (memory,) = found["memories"]
    assert (memory["title"], memory["project_id"], memory["classification"]) == ("Printer", desk.project_id, "INTERNAL")
    (passage,) = found["documents"]
    assert (passage["document_id"], passage["place"], passage["by"]) == ("d", "p. 2", "WORDS")
    assert len(passage["text"]) == text_search.TEXT_MAX + 1 and found["withheld"] == {"documents": 1, "projects": 0}
    assert knowledge.asked == [(desk.project_id, DataClassification.RESTRICTED)]


def test_a_project_above_the_chosen_level_is_counted_and_not_looked_at(desk: Desk, tmp_path: Path, ask: Any) -> None:
    hidden = another(desk, tmp_path, "Hidden", level="restricted")
    word = f"kumquat{uuid4().hex[:8]}"
    remember(desk, "Open", f"{word} here"), remember(hidden, "Secret", f"{word} there")
    knowledge = Passages()
    found = ask(knowledge, word, None, "INTERNAL")
    assert [row["title"] for row in found["memories"]] == ["Open"] and found["withheld"]["projects"] >= 1
    assert hidden.project_id not in {project for project, _ in knowledge.asked}
    assert name_of(hidden) not in str(found)
    assert {row["title"] for row in ask(knowledge, word, None)["memories"]} == {"Open", "Secret"}


def test_memories_answer_when_the_knowledge_database_does_not_and_it_is_asked_once(desk: Desk, tmp_path: Path, ask: Any) -> None:
    other = another(desk, tmp_path)
    remember(desk, "One", "quince jam"), remember(other, "Two", "quince tree")
    knowledge = Passages(fails="KNOWLEDGE_UNAVAILABLE")
    found = ask(knowledge, "quince", None)
    assert {"One", "Two"} <= {row["title"] for row in found["memories"]}
    assert found["unavailable"] == {"documents": "KNOWLEDGE_UNAVAILABLE"} and len(knowledge.asked) == 1
    assert ask(None, "quince", desk.project_id)["unavailable"] == {"documents": "KNOWLEDGE_NOT_CONFIGURED"}


def test_projects_that_were_not_reached_in_time_are_named(desk: Desk, ask: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(text_search, "SECONDS", -1.0)
    assert ask(Passages(), "quince", desk.project_id)["not_reached"] == [name_of(desk)]


# --- routes -----------------------------------------------------------------------------------------------------------
def test_the_routes(desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_HOME", str(tmp_path))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "pados.env"))
    app = FastAPI()

    @contextmanager
    def shared(_settings: Any) -> Iterator[Session]:
        with desk.session.begin_nested():
            yield desk.session

    register_planning_routes(app, SimpleNamespace(product_workspace_root=str(tmp_path)), control_auth=Depends(lambda: None),
                             session_scope=shared, knowledge=Passages())
    client = TestClient(app)
    root = f"/control/projects/{desk.project_id}"
    assert client.get(f"{root}/progress").json()["project"]["goals_open"] == 1
    assert client.get(f"/control/projects/{uuid4()}/progress").status_code == 404
    order = [row["id"] for row in client.get("/control/today").json()["portfolio"]]
    turned = list(reversed(order))
    moved = client.post("/control/project-order", json={"order": turned, "expected": order})
    assert [row["id"] for row in moved.json()["portfolio"]] == turned
    if len(order) > 1:
        assert client.post("/control/project-order", json={"order": turned, "expected": order}).status_code == 409
    found = client.get("/control/search/text", params={"q": "guide", "project_id": desk.project_id, "ceiling": "INTERNAL"})
    assert found.json()["ceiling"] == "INTERNAL" and len(found.json()["documents"]) == 1
    assert client.get("/control/search/text", params={"q": "  "}).status_code == 422
    assert client.get("/control/search/text", params={"q": "x", "ceiling": "ANY"}).status_code == 422
