# SPDX-License-Identifier: AGPL-3.0-only
"""What the MCP server reads and the one draft it writes, over the services the Control Center uses.

Each function names the fields it gives. A folder path, a run, a result candidate, an approval's text and the number of
withheld documents are not among them.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy.orm import Session

from pados.config import Settings
from pados.control.service import append_sync_event
from pados.db.engine import session_scope
from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError
from pados.project_knowledge.service import KnowledgeService
from pados.work_management import decisions, goals, tasks
from pados.work_management.common import load_goal, rows

CALL_EVENT = "MCP_CLIENT_CALL"
DRAFT_EVENT = "MCP_DRAFT_SUBMITTED"
DRAFTS_PER_DAY = 50
ROWS_MAX = 100
PASSAGE_MAX = 20_000
# An approval's text can hold paths, commands, addresses and arguments, whichever part of PADOS wrote it. So only kinds
# whose title a person wrote as a title are passed on; every other one, also a future one, gets a fixed title.
_TITLED_DECISIONS = frozenset({"RECOVERY", "PROJECT"})
_FIXED_TITLES = {"RESULT": "A result waits for acceptance", "PLAN": "A plan waits for approval",
                 "DRAFT": "A task sent from a phone needs its kind of work"}


@dataclass(frozen=True)
class ProjectFacts:
    project_id: str
    name: str
    status: str
    classification: DataClassification


@dataclass(frozen=True)
class Draft:
    goal_id: str
    title: str
    description: str
    acceptance_criteria: tuple[str, ...]
    idempotency_key: str


class ProjectData(Protocol):
    def projects(self, project_ids: tuple[str, ...]) -> list[ProjectFacts]: ...

    def goals(self, project_id: str) -> list[dict[str, Any]]: ...

    def tasks(self, project_id: str, goal_id: str) -> list[dict[str, Any]]: ...

    def decisions(self, project_id: str) -> list[dict[str, Any]]: ...

    def search(self, project_id: str, query: str, ceiling: DataClassification, limit: int) -> dict[str, Any]: ...

    def evidence(self, project_id: str, evidence_id: str) -> dict[str, Any]: ...

    def submit(self, project_id: str, draft: Draft, audit: dict[str, Any]) -> dict[str, Any]: ...

    def record(self, project_id: str | None, audit: dict[str, Any]) -> None: ...


def _level(value: object) -> DataClassification:
    try:
        return DataClassification(str(value or "").strip().upper())
    except ValueError:
        return DataClassification.RESTRICTED  # an unknown level is the strictest one


def _decision_title(item: dict[str, Any]) -> str:
    if item["kind"] in _TITLED_DECISIONS and item["approval_id"] is None:
        return str(item["title"])
    return _FIXED_TITLES.get(item["kind"], "An approval waits for a decision")


def _iso(value: object) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


class ControlData:
    """``ProjectData`` over this installation's databases."""

    def __init__(self, settings: Settings,
                 scope: Callable[[Settings], AbstractContextManager[Session]] = session_scope) -> None:
        self._settings = settings
        self._scope = scope
        self._service: KnowledgeService | None = None

    def _knowledge(self) -> KnowledgeService:
        self._service = self._service or KnowledgeService(self._settings)
        return self._service

    def projects(self, project_ids: tuple[str, ...]) -> list[ProjectFacts]:
        with self._scope(self._settings) as session:
            found = rows(session, "SELECT id::text AS id, name, status, classification FROM projects "
                         "WHERE id = ANY(CAST(:ids AS uuid[])) ORDER BY name, id", {"ids": list(project_ids)})
        return [ProjectFacts(row["id"], str(row["name"]), str(row["status"]).upper(), _level(row["classification"]))
                for row in found]

    def goals(self, project_id: str) -> list[dict[str, Any]]:
        with self._scope(self._settings) as session:
            found = [goals.goal_view(goal) for goal in goals.list_goals(session, project_id)]
        return [{key: goal[key] for key in ("id", "objective", "status", "closed", "version", "desired_outcomes",
                                            "success_criteria", "constraints")} for goal in found]

    def tasks(self, project_id: str, goal_id: str) -> list[dict[str, Any]]:
        with self._scope(self._settings) as session:
            found = tasks.load_tasks(session, load_goal(session, project_id, goal_id))
        return [{**{key: row[key] for key in ("id", "parent_id", "title", "description", "acceptance_criteria",
                                              "work_kind", "revision")},
                 "reported_done": row["reported_done_at"] is not None} for row in found]

    def decisions(self, project_id: str) -> list[dict[str, Any]]:
        with self._scope(self._settings) as session:
            found = decisions.decision_queue(session, None, project_id)["items"]
        return [{"id": item["id"], "kind": item["kind"], "title": _decision_title(item), "decided_in": item["where"],
                 "goal_id": item["goal_id"], "created_at": _iso(item["created_at"])} for item in found]

    def search(self, project_id: str, query: str, ceiling: DataClassification, limit: int) -> dict[str, Any]:
        found = self._knowledge().search(project_id, query, ceiling=ceiling, limit=limit)
        keys = ("evidence_id", "document_id", "title", "classification", "version", "anchor_label", "section", "quote")
        return {"mode": found["mode"], "some_documents_withheld": found["withheld_documents"] > 0,
                "results": [{key: item[key] for key in keys} for item in found["results"]]}

    def evidence(self, project_id: str, evidence_id: str) -> dict[str, Any]:
        found = self._knowledge().evidence(project_id, evidence_id)
        keys = ("document_id", "title", "classification", "version", "is_latest_version", "anchor_label", "section",
                "content_hash", "quote")
        return {"evidence_id": found["id"], **{key: found[key] for key in keys}, "passage": found["text"][:PASSAGE_MAX],
                "passage_truncated": len(found["text"]) > PASSAGE_MAX}

    def submit(self, project_id: str, draft: Draft, audit: dict[str, Any]) -> dict[str, Any]:
        """The draft and its audit entry, or neither. A draft has no kind of work, so no plan can run it as it is."""
        payload = tasks.TaskCreate(title=draft.title, description=draft.description, work_kind=None,
                                   acceptance_criteria=list(draft.acceptance_criteria),
                                   idempotency_key=draft.idempotency_key)
        with self._scope(self._settings) as session:
            load_goal(session, project_id, draft.goal_id, lock=True)  # drafts of one goal are counted one after another
            made = rows(session, "SELECT count(*) AS n FROM control_sync_events WHERE event_type = :kind "
                        "AND payload_json->>'client_id' = :client AND event_time > now() - interval '1 day'",
                        {"kind": DRAFT_EVENT, "client": audit["client_id"]})[0]["n"]
            if int(made) >= DRAFTS_PER_DAY:
                raise ExtensionError("MCP_DRAFT_LIMIT_REACHED")
            row = tasks.create_task(session, project_id, draft.goal_id, payload)
            append_sync_event(session, project_id, DRAFT_EVENT, {**audit, "task_id": row["id"]})
        return {"task_id": row["id"], "goal_id": draft.goal_id}

    def record(self, project_id: str | None, audit: dict[str, Any]) -> None:
        with self._scope(self._settings) as session:
            append_sync_event(session, project_id, CALL_EVENT, audit)
