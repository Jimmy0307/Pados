# SPDX-License-Identifier: AGPL-3.0-only
"""Reading task drafts and their dependencies (``project_task_drafts``), for one goal or for many at once."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.orm import Session

from pados.work_management.common import GoalLineage, rows
from pados.work_management.graph import Node, TaskGraph


def tasks_of(session: Session, goal_ids: Sequence[str], *, archived: bool = False) -> list[dict[str, Any]]:
    """The tasks of the goals with these first-version ids, in the order a person sees within each goal."""
    clause = "" if archived else " AND archived_at IS NULL"
    return rows(session, "SELECT id::text AS id, project_goal_id::text AS goal_id, parent_id::text AS parent_id, title, "
                "description, acceptance_criteria, work_kind, work_inputs, position, revision, reported_done_at, archived_at, "
                "content_hash, created_at, updated_at, start_date, due_date, priority, milestone_id::text AS milestone_id, "
                f"owner_label FROM project_task_drafts WHERE project_goal_id = ANY(CAST(:goals AS uuid[])){clause} "
                "ORDER BY position, created_at, id", {"goals": list(goal_ids)}) if goal_ids else []


def dependencies_of(session: Session, goal_ids: Sequence[str]) -> list[tuple[str, str]]:
    found = rows(session, "SELECT task_id::text AS task, depends_on_id::text AS needed "
                 "FROM project_task_draft_dependencies WHERE project_goal_id = ANY(CAST(:goals AS uuid[])) "
                 "ORDER BY created_at, depends_on_id", {"goals": list(goal_ids)}) if goal_ids else []
    return [(str(row["task"]), str(row["needed"])) for row in found]


def load_tasks(session: Session, goal: GoalLineage, *, archived: bool = False) -> list[dict[str, Any]]:
    return tasks_of(session, [goal.root_id], archived=archived)


def load_dependencies(session: Session, goal: GoalLineage) -> list[tuple[str, str]]:
    return dependencies_of(session, [goal.root_id])


def build_graph(tasks: Sequence[Mapping[str, Any]], edges: Sequence[tuple[str, str]],
                outside: Mapping[str, tuple[str, ...]] | None = None) -> TaskGraph:
    return TaskGraph.build((Node(row["id"], row["parent_id"], int(row["position"])) for row in tasks), edges, outside)
