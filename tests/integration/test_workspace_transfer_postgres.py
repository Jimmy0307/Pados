# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the D1 fixtures are imported by name and requested as test parameters
"""Taking a project's plan out and in, and the search over everything, on PostgreSQL (rolled back)."""
from __future__ import annotations

import copy
import csv
import io
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from pados.memory import service as memory_service
from pados.project_knowledge.errors import KnowledgeError
from pados.work_management import planning, search, transfer
from pados.work_management.board import planning_page
from pados.work_management.planning import GoalSchedule, MilestoneCreate
from pados.work_management.transfer import ImportApply, ImportPreview
from tests.integration.test_rc2_approval_binding_postgres import session  # noqa: F401
from tests.integration.test_work_management_postgres import Desk, desk, edit, refused  # noqa: F401
from tests.integration.test_workspace_planning_postgres import DAY, another, archive, link, plan_task, report


def filled(desk: Desk) -> None:
    """A goal with a tree, a dependency, dates, a milestone, a finished manual task and a link to another project."""
    stone = planning.create_milestone(desk.session, desk.project_id, MilestoneCreate(
        title="測試版", due_date=DAY, idempotency_key="m"))
    parent = desk.add("準備", kind=None, description="Two\nlines", acceptance_criteria=["Seen"])
    child, last = desk.add("Child", parent, kind=None), desk.add("Check links")
    desk.needs(last, child)
    plan_task(desk, last, start_date=DAY, due_date=DAY + timedelta(days=2), priority="HIGH", owner_label="小林",
              milestone_id=stone)
    report(desk, child)
    planning.schedule_goal(desk.session, desk.project_id, desk.goal_id, GoalSchedule(due_date=DAY, expected_revision=0))


def exported(desk: Desk) -> dict[str, Any]:
    return dict(transfer.export_project(desk.session, desk.project_id)["document"])


def preview(desk: Desk, document: dict[str, Any]) -> dict[str, Any]:
    return transfer.preview_import(desk.session, desk.project_id, ImportPreview(document=document))


def bring_in(desk: Desk, document: dict[str, Any], key: str = "i-1", digest: str | None = None) -> dict[str, Any]:
    return transfer.apply_import(desk.session, desk.project_id, ImportApply(
        document=document, expected_digest=digest or preview(desk, document)["digest"], idempotency_key=key))


def without(document: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value for key, value in document.items() if key not in {"exported_at", *keys}}


# --- export and import ------------------------------------------------------------------------------------------------
def test_a_plan_goes_out_and_into_another_project_and_is_the_same_there(desk: Desk, tmp_path: Path) -> None:
    filled(desk)
    other = another(desk, tmp_path)
    link(desk, other)
    document = exported(desk)
    assert document["left_out"] == {"links_to_other_goals": 1, "closed_goals": 0}
    target = another(desk, tmp_path, "Target")
    before = planning_page(desk.session, target.project_id)
    seen = preview(target, document)
    assert planning_page(desk.session, target.project_id) == before  # looking writes nothing
    result = bring_in(target, document, digest=seen["digest"])
    assert (seen["goals"][0]["tasks"], seen["goals"][0]["dependencies"], seen["milestones_new"]) == (3, 1, 1)
    again = exported(target)
    assert again["goals"][1:] == document["goals"] and again["milestones"] == document["milestones"]
    page = next(goal for goal in planning_page(desk.session, target.project_id)["goals"]
                if goal["id"] == result["goals"][0]["goal_id"])
    assert page["status"] == "DRAFT" and all(card["state"] != "DONE" for card in page["tasks"])


def test_a_kind_this_installation_lacks_is_named_and_left_for_a_person(desk: Desk, tmp_path: Path) -> None:
    desk.add("Check links")
    document = copy.deepcopy(exported(desk))
    document["goals"][0]["tasks"][0]["work_kind"] = "FROM_ANOTHER_VERSION"
    target = another(desk, tmp_path, "Target")
    assert preview(target, document)["goals"][0]["tasks_without_kind"] == 1
    bring_in(target, document)
    assert exported(target)["goals"][-1]["tasks"][0]["work_kind"] is None


def test_inputs_go_with_a_task_but_never_a_document_of_this_installation() -> None:
    row = {"work_kind": "SUMMARIZE", "work_inputs": {"documents": [{"document_id": "d", "version": 1}], "other": "x"}}
    assert transfer._portable_inputs(row) == {}


def test_the_file_holds_no_id_state_report_or_run(desk: Desk) -> None:
    filled(desk)
    shown = str(exported(desk))
    assert desk.project_id not in shown and desk.goal_id not in shown
    assert not any(word in shown for word in ("reported", "'state'", "content_hash", "revision", "root_path"))


def test_the_same_import_twice_makes_one_goal_and_a_changed_file_is_refused(desk: Desk) -> None:
    filled(desk)
    document = exported(desk)
    assert preview(desk, document)["goals"][0]["same_name_exists"] is True
    first, second = bring_in(desk, document), bring_in(desk, document)
    assert first["goals"] == second["goals"] and second["replayed"] is True
    changed = copy.deepcopy(document)
    changed["goals"][0]["objective"] = "Other"
    refused("IMPORT_FILE_CHANGED_SINCE_PREVIEW", lambda: bring_in(desk, changed, digest=preview(desk, document)["digest"]))
    refused("IMPORT_IDEMPOTENCY_CONTENT_CONFLICT", lambda: bring_in(desk, changed))


def _broken(document: dict[str, Any], change: str) -> dict[str, Any]:
    made = copy.deepcopy(document)
    tasks = made["goals"][0]["tasks"]
    if change == "schema":
        made["schema_version"] = "pados.project-plan-export.v9"
    elif change == "extra":
        tasks[0]["state"] = "DONE"
    elif change == "unknown":
        tasks[0]["depends_on"] = ["t99"]
    elif change == "repeated":
        tasks[1]["key"] = tasks[0]["key"]
    elif change == "cycle":
        by_title = {row["title"]: row for row in tasks}
        by_title["Child"]["depends_on"] = [by_title["Check links"]["key"]]
    return made


@pytest.mark.parametrize(("change", "code"), [
    ("schema", "IMPORT_SCHEMA_UNKNOWN"), ("extra", "IMPORT_FILE_INVALID"), ("unknown", "IMPORT_KEY_UNKNOWN"),
    ("repeated", "IMPORT_KEY_REPEATED"), ("cycle", "TASK_DEPENDENCY_CYCLE")])
def test_a_file_that_breaks_a_rule_is_refused_whole(desk: Desk, change: str, code: str) -> None:
    filled(desk)
    before = planning_page(desk.session, desk.project_id)
    refused(code, lambda: preview(desk, _broken(exported(desk), change)))
    assert planning_page(desk.session, desk.project_id) == before


def test_an_import_does_not_lower_the_classification_or_change_an_archived_project(desk: Desk, tmp_path: Path) -> None:
    hidden = another(desk, tmp_path, "Hidden", level="restricted")
    refused("IMPORT_LOWERS_CLASSIFICATION", lambda: preview(desk, exported(hidden)))
    preview(hidden, exported(desk))
    document = exported(desk)
    archive(desk)
    refused("PROJECT_IS_ARCHIVED", lambda: preview(desk, document))


def test_the_csv_file_shows_text_and_runs_no_formula(desk: Desk) -> None:
    filled(desk)
    desk.add('=HYPERLINK("http://x","y")', kind=None, description=" +1")
    made = transfer.export_csv(desk.session, desk.project_id)
    assert made["content"].startswith("\ufeff") and made["file_name"].endswith("-tasks.csv")
    found = list(csv.DictReader(io.StringIO(made["content"].lstrip("\ufeff"))))
    by_task = {row["task"]: row for row in found}
    assert (by_task["Child"]["parent"], by_task["Child"]["state"], by_task["Child"]["level"]) == ("準備", "DONE", "2")
    assert (by_task["Check links"]["waits_for"], by_task["Check links"]["milestone"]) == ("Child", "測試版")
    assert '\'=HYPERLINK("http://x","y")' in by_task and found[-1]["description"] == "'+1"


# --- search -----------------------------------------------------------------------------------------------------------
class Titles:
    """The knowledge database, which is another one."""

    def __init__(self) -> None:
        self.asked: list[tuple[list[str], list[str]]] = []

    def find_titles(self, project_ids: list[str], patterns: list[str], limit: int) -> list[dict[str, Any]]:
        self.asked.append((project_ids, patterns))
        return [{"id": "d-1", "project_id": project_ids[0], "title": "列印手冊", "status": "ACTIVE"}]


class Offline:
    def find_titles(self, project_ids: list[str], patterns: list[str], limit: int) -> list[dict[str, Any]]:
        raise KnowledgeError("KNOWLEDGE_UNAVAILABLE")


def found(desk: Desk, query: str, project: str | None = None, knowledge: Any = None, workspace: str = "") -> dict[str, Any]:
    return search.answer(search.search_work(desk.session, query, project, workspace=workspace), knowledge)


def titles(page: dict[str, Any], kind: str) -> list[str]:
    return [row["title"] for row in page["groups"][kind]]


def test_search_finds_chinese_parts_of_names_and_treats_wildcards_as_text(desk: Desk) -> None:
    mark = uuid4().hex[:8]
    desk.add(f"整理列印設定 {mark}", kind=None)
    desk.add(f"100% {mark}", kind=None)
    assert titles(found(desk, f"列印 {mark}"), "tasks") == [f"整理列印設定 {mark}"]
    assert titles(found(desk, f"% {mark}"), "tasks") == [f"100% {mark}"]
    assert titles(found(desk, f"_ {mark}"), "tasks") == []
    for query in ("", "   ", "x" * 101):
        refused("SEARCH_QUERY_INVALID", lambda query=query: found(desk, query))


def test_a_project_scope_looks_at_nothing_else(desk: Desk, tmp_path: Path) -> None:
    other, mark = another(desk, tmp_path), uuid4().hex[:8]
    desk.add(f"Mine {mark}", kind=None)
    other.add(f"Theirs {mark}", kind=None)
    memory_service.add_memory_record(
        desk.session, project_id=other.project_id, memory_type="decision", title=f"Theirs {mark}",
        content_summary="Never shown here", source_type="manual", source_uri="test")
    knowledge = Titles()
    page = found(desk, mark, desk.project_id, knowledge)
    assert titles(page, "tasks") == [f"Mine {mark}"] and titles(page, "memory") == []
    assert knowledge.asked[0][0] == [desk.project_id]
    everywhere = found(desk, mark)
    assert titles(everywhere, "memory") == [f"Theirs {mark}"] and "Never shown here" not in str(everywhere)


def test_a_goal_is_found_once_with_its_present_text(desk: Desk) -> None:
    mark = uuid4().hex[:8]
    edit(desk, f"First {mark}")
    desk.confirm()
    edit(desk, f"Second {mark}")  # a new draft version beside the confirmed one
    page = found(desk, mark)
    assert [(row["id"], row["title"]) for row in page["groups"]["goals"]] == [(desk.goal_id, f"Second {mark}")]


def test_projects_files_and_documents_are_found_and_a_closed_area_is_named(desk: Desk, tmp_path: Path) -> None:
    folder = Path(str(desk.session.execute(text("SELECT root_path FROM projects WHERE id = CAST(:p AS uuid)"),
                                           {"p": desk.project_id}).scalar_one()))
    (folder / "列印說明.md").write_text("x", encoding="utf-8")
    page = found(desk, "列印", desk.project_id, Titles(), workspace=str(tmp_path))
    assert titles(page, "files") == ["列印說明.md"] and titles(page, "documents") == ["列印手冊"]
    assert titles(found(desk, "rc2-d1", desk.project_id), "projects")
    assert found(desk, "x", desk.project_id, Offline())["unavailable"] == {"documents": "KNOWLEDGE_UNAVAILABLE"}
    assert found(desk, "x", desk.project_id)["unavailable"] == {"documents": "KNOWLEDGE_NOT_CONFIGURED"}
