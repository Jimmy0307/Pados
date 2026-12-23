# SPDX-License-Identifier: AGPL-3.0-only
"""Rename, archive and restore a project. Nothing is deleted and no file is moved.

The folder of a project keeps the name it was made with; renaming changes the name people see. An archived project
leaves the everyday lists and its goals, tasks and plans can not be changed until it is restored. Its records, files,
results and history stay where they are. A project with work that is still running can not be archived.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control import product_projects
from pados.control import service as control_service
from pados.work_management.actions import TERMINAL
from pados.work_management.common import ARCHIVED_PROJECT, WorkRefused, hold_project, rows

ACTIVE = "active"


class ProjectRename(BaseModel):
    name: str = Field(max_length=1000)
    description: str = Field(default="", max_length=20_000)
    expected_name: str = Field(max_length=1000)
    expected_description: str = Field(default="", max_length=20_000)


class ProjectArchive(BaseModel):
    expected_name: str = Field(max_length=1000)


def _locked(session: Session, project_id: str) -> dict[str, Any]:
    found = rows(session, "SELECT id::text AS id, name, status, COALESCE(configuration->>'description', '') AS description "
                 "FROM projects WHERE id = CAST(:id AS uuid) FOR UPDATE", {"id": project_id})
    if not found:
        raise WorkRefused("PROJECT_NOT_FOUND", 404)
    return found[0]


def rename_project(session: Session, project_id: str, payload: ProjectRename) -> dict[str, Any]:
    name, description, _ = product_projects.validate_request(product_projects.ProjectCreate(
        name=payload.name, description=payload.description, idempotency_key="rename"))
    product_projects.lock_project_names(session)
    row = _locked(session, project_id)
    if (row["name"], row["description"]) != (payload.expected_name, payload.expected_description):
        raise WorkRefused("PROJECT_CHANGED_SINCE_READ")
    if row["status"] == ARCHIVED_PROJECT:
        raise WorkRefused("PROJECT_IS_ARCHIVED")
    if (name, description) == (row["name"], row["description"]):
        return product_projects.project_view(session, project_id)
    if rows(session, "SELECT 1 AS taken FROM projects WHERE lower(name) = lower(:name) AND id <> CAST(:id AS uuid) LIMIT 1",
            {"name": name, "id": project_id}):
        raise WorkRefused("PROJECT_NAME_TAKEN")
    session.execute(text("UPDATE projects SET name = :name, updated_at = now(), "
                         "configuration = jsonb_set(configuration, '{description}', to_jsonb(CAST(:description AS text))) "
                         "WHERE id = CAST(:id AS uuid)"), {"id": project_id, "name": name, "description": description})
    control_service.append_sync_event(session, project_id, "PROJECT_RENAMED", {
        "from": {"name": row["name"], "description": row["description"]}, "to": {"name": name, "description": description}})
    return product_projects.project_view(session, project_id)


def _running(session: Session, project_id: str) -> int:
    found = rows(session, """
        SELECT (SELECT count(*) FROM task_loops WHERE project_id = CAST(:id AS uuid) AND status <> ALL(:ended))
             + (SELECT count(*) FROM worker_jobs WHERE project_id = CAST(:id AS uuid) AND completed_at IS NULL) AS running""",
                 {"id": project_id, "ended": list(TERMINAL)})
    return int(found[0]["running"])


def _set_status(session: Session, project_id: str, status: str, event: str) -> dict[str, Any]:
    session.execute(text("UPDATE projects SET status = :status, updated_at = now() WHERE id = CAST(:id AS uuid)"),
                    {"id": project_id, "status": status})
    control_service.append_sync_event(session, project_id, event, {"project_id": project_id})
    return product_projects.project_view(session, project_id)


def _expected(session: Session, project_id: str, payload: ProjectArchive) -> dict[str, Any]:
    hold_project(session, project_id, alone=True)
    row = _locked(session, project_id)
    if row["name"] != payload.expected_name:
        raise WorkRefused("PROJECT_CHANGED_SINCE_READ")
    return row


def archive_project(session: Session, project_id: str, payload: ProjectArchive) -> dict[str, Any]:
    row = _expected(session, project_id, payload)
    if row["status"] == ARCHIVED_PROJECT:
        return product_projects.project_view(session, project_id)
    if _running(session, project_id):
        raise WorkRefused("PROJECT_HAS_ACTIVE_RUN")
    return _set_status(session, project_id, ARCHIVED_PROJECT, "PROJECT_ARCHIVED")


def restore_project(session: Session, project_id: str, payload: ProjectArchive) -> dict[str, Any]:
    row = _expected(session, project_id, payload)
    if row["status"] != ARCHIVED_PROJECT:
        return product_projects.project_view(session, project_id)
    return _set_status(session, project_id, ACTIVE, "PROJECT_RESTORED")
