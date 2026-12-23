# SPDX-License-Identifier: AGPL-3.0-only
"""Shared refusals, text checks and the goal lineage lock of the work management services."""
from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError, require_uuid
from pados.memory.security import holds_credential
from pados.project_goal import repository

GOVERNED = ("APPROVED", "ACTIVE", "AT_RISK", "WAITING_HUMAN", "BLOCKED")
CLOSED = ("CANCELLED", "ACHIEVED", "PARTIALLY_ACHIEVED", "FAILED", "SUPERSEDED")
ARCHIVED_PROJECT = "archived"


class WorkRefused(ProductControlError):
    """A refusal with a stable code; ``detail`` names the items it is about, for the person."""

    def __init__(self, code: str, status: int = 409, detail: str = "") -> None:
        super().__init__(code, status)
        self.detail = detail

    @property
    def message(self) -> str:
        return f"{self.code}: {self.detail}" if self.detail else self.code


def rows(session: Session, sql: str, values: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(sql), values).mappings().all()]


def as_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _controls(value: str) -> bool:
    return any(unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"} and ch not in "\n\t\r" for ch in value)


def clean_text(value: str, *, limit: int, code: str, required: bool = False, lines: bool = False) -> str:
    """One line unless ``lines``: titles become numbered lines of the text a person approves."""
    cleaned = value.strip()
    if (not lines and any(ch in cleaned for ch in "\n\r\t")) or (required and not cleaned) or len(cleaned) > limit or _controls(cleaned):
        raise WorkRefused(code, 422)
    if holds_credential(cleaned):
        raise WorkRefused("WORK_TEXT_LOOKS_LIKE_A_KEY", 422)
    return cleaned


def clean_list(values: Sequence[str], *, limit: int, code: str, most: int = 20, required: bool = False) -> list[str]:
    cleaned = [item for item in (clean_text(value, limit=limit, code=code) for value in values) if item]
    if len(cleaned) > most or (required and not cleaned):
        raise WorkRefused(code, 422)
    return cleaned


@dataclass(frozen=True)
class GoalLineage:
    """Every version of one goal, oldest first. The first id is the goal's lasting identity."""

    project_id: str
    versions: tuple[dict[str, Any], ...]

    @property
    def root_id(self) -> str:
        return str(self.versions[0]["id"])

    def number_of(self, version_id: str) -> int:
        """1, 2, 3 within this goal (``project_goals.version`` counts over the whole project)."""
        return [str(row["id"]) for row in self.versions].index(version_id) + 1

    @property
    def current(self) -> dict[str, Any]:
        """The newest version that was not withdrawn or replaced.

        An archived goal has none: it shows the last version a person confirmed, or else its last version.
        """
        alive = [row for row in self.versions if row["status"] not in {"CANCELLED", "SUPERSEDED"}]
        confirmed = [row for row in self.versions if row["approved_at"] is not None]
        return (alive or confirmed or list(self.versions))[-1]

    @property
    def governed(self) -> dict[str, Any] | None:
        """The confirmed version in force, if there is one."""
        return next((row for row in reversed(self.versions) if row["status"] in GOVERNED), None)

    @property
    def closed(self) -> bool:
        return self.governed is None and self.current["status"] in CLOSED


_LINEAGE = """
    WITH RECURSIVE up AS (
      SELECT id, supersedes_goal_id FROM project_goals
      WHERE id = CAST(:id AS uuid) AND project_id = CAST(:project_id AS uuid)
      UNION SELECT g.id, g.supersedes_goal_id FROM project_goals g JOIN up ON g.id = up.supersedes_goal_id
    ), down AS (
      SELECT id FROM up WHERE supersedes_goal_id IS NULL
      UNION SELECT g.id FROM project_goals g JOIN down ON g.supersedes_goal_id = down.id
    )
    SELECT g.* FROM project_goals g JOIN down ON down.id = g.id ORDER BY g.version"""


def _change_key(project_id: str) -> int:
    return int.from_bytes(hashlib.sha256(f"pados.project-work:{project_id}".encode()).digest()[:8], "big", signed=True)


def hold_project(session: Session, project_id: str, *, alone: bool = False) -> None:
    """Changes of goals and tasks share this lock; archiving a project takes it ``alone``, so neither crosses the other."""
    taken = "pg_advisory_xact_lock" if alone else "pg_advisory_xact_lock_shared"
    session.execute(text(f"SELECT {taken}(:key)"), {"key": _change_key(project_id)})


def require_live_project(session: Session, project_id: str) -> None:
    """Hold the project for a change; an archived project is read only until it is restored."""
    hold_project(session, project_id)
    status = session.execute(text("SELECT status FROM projects WHERE id = CAST(:id AS uuid)"),
                             {"id": project_id}).scalar_one_or_none()
    if status == ARCHIVED_PROJECT:
        raise WorkRefused("PROJECT_IS_ARCHIVED")


def load_goal(session: Session, project_id: str, goal_id: str, *, lock: bool = False) -> GoalLineage:
    """The goal that ``goal_id`` (any of its versions) belongs to, in this project only.

    With ``lock`` the first version's row is locked, so all changes of one goal and its tasks run one after another.
    """
    values = {"id": require_uuid(goal_id), "project_id": require_uuid(project_id)}
    versions = rows(session, _LINEAGE, values)
    if not versions:
        raise WorkRefused("GOAL_NOT_FOUND", 404)
    if lock:
        require_live_project(session, values["project_id"])
        session.execute(text("SELECT id FROM project_goals WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                        {"id": str(versions[0]["id"])})
        versions = rows(session, _LINEAGE, values)
    return GoalLineage(project_id=values["project_id"], versions=tuple(versions))


def record(session: Session, goal: GoalLineage, event_type: str, payload: dict[str, Any], key: str) -> None:
    """The append-only history of the goal and its tasks."""
    repository.append_event(session, project_id=goal.project_id, goal_id=goal.root_id, event_type=event_type,
                            payload=payload, idempotency_key=key)


def require_open(goal: GoalLineage) -> None:
    if goal.closed:
        raise WorkRefused("GOAL_IS_CLOSED")
