# SPDX-License-Identifier: AGPL-3.0-only
"""What stopped or never started, and what can be done about it: loops, jobs, approvals nobody used, factory runs.

PROJECTION ONLY.

``actions`` are the routes that exist and that this state accepts. ``advice`` is a closed code the page explains; it
is there also when there is nothing to press, so an item never ends in a dead end. Whatever a person does here goes
through the ordinary governed route; nothing is repaired by reading this list.

``severity`` UNKNOWN is not a problem: a factory run that is not finished may have stopped, or somebody may be working
on it at a terminal, and the server cannot tell which.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from pados.work_management.actions import NEEDS_NEW_PLAN
from pados.work_management.common import rows
from pados.work_management.factory_view import list_factory_runs
from pados.work_management.runs import list_runs

RECENT_DAYS = 14
_LISTED = 50
_WAITING = {"PAUSED", "WAITING_HUMAN", "FAILED_RECOVERABLE", "BLOCKED"}
_ENDED_BADLY = {"FAILED_TERMINAL", "TIMED_OUT", "PARTIALLY_COMPLETED"}
_JOB_ENDED_BADLY = {"FAILED", "TIMED_OUT"}

_REPLACED = """
    SELECT l.id::text AS id FROM task_loops l WHERE l.status = ANY(:ended) AND (
      l.completed_at < now() - make_interval(days => :days)
      OR EXISTS (SELECT 1 FROM project_plans old JOIN project_plans new ON new.supersedes_plan_id = old.id
                 WHERE old.task_graph->>'request_id' = l.request_id::text))"""

_OLD_JOBS = """
    SELECT id::text AS id FROM worker_jobs WHERE status = ANY(:ended)
      AND COALESCE(completed_at, queued_at) < now() - make_interval(days => :days)"""

_STALE_APPROVALS = """
    SELECT p.id::text AS id, g.project_id::text AS project_id, pr.name AS project_name, g.objective,
           p.project_goal_id::text AS goal_id, a.expires_at AS last_activity_at
    FROM project_plans p JOIN project_goals g ON g.id = p.project_goal_id JOIN projects pr ON pr.id = g.project_id
    JOIN control_approvals a ON a.id::text = p.task_graph->>'approval_id'
    WHERE p.status = 'DRAFT' AND a.status = 'APPROVED' AND a.expires_at <= now() AND a.consumed_by_loop_id IS NULL
      AND (CAST(:project AS uuid) IS NULL OR g.project_id = CAST(:project AS uuid))
    ORDER BY a.expires_at DESC LIMIT :limit"""

# Asked for and approved, and nobody pressed start (a closed page, another device), or the approval ran out meanwhile.
_UNSTARTED = """
    SELECT r.id::text AS id, r.id::text AS request_id, r.project_id::text AS project_id, p.name AS project_name,
           r.title AS objective, a.expires_at <= now() AS expired, g.goal_id,
           COALESCE(a.decided_at, a.created_at) AS last_activity_at
    FROM control_work_requests r JOIN projects p ON p.id = r.project_id
    JOIN LATERAL (SELECT * FROM control_approvals WHERE subject_kind = 'WORK_ROUTE' AND project_id = r.project_id
                    AND subject_json->>'request_id' = r.id::text ORDER BY (status IN ('PENDING','APPROVED')) DESC,
      created_at DESC, id DESC LIMIT 1) a ON true
    LEFT JOIN LATERAL (SELECT project_goal_id::text AS goal_id, status FROM project_plans
                       WHERE task_graph->>'request_id' = r.id::text LIMIT 1) g ON true
    WHERE a.status = 'APPROVED' AND a.consumed_by_loop_id IS NULL AND r.body LIKE '{%'
      AND NOT EXISTS (SELECT 1 FROM task_loops l WHERE l.request_id = r.id)
      AND NOT EXISTS (SELECT 1 FROM worker_jobs j WHERE j.request_id = r.id)
      AND (g.goal_id IS NULL OR (g.status = 'DRAFT' AND a.expires_at > now()))
      AND COALESCE(a.decided_at, a.created_at) > now() - make_interval(days => :days)
      AND (CAST(:project AS uuid) IS NULL OR r.project_id = CAST(:project AS uuid))
    ORDER BY last_activity_at DESC LIMIT :limit"""


def _advice(run: dict[str, Any]) -> str:
    if run["stale"]:
        return "RECONCILE"
    if run["status"] in _ENDED_BADLY or run["status"] == "BLOCKED" or run["code"] in NEEDS_NEW_PLAN:
        return "NEW_PLAN" if run["goal_id"] else "NEW_REQUEST"
    return "RESUME_OR_STOP"


def _from_loop(run: dict[str, Any]) -> dict[str, Any]:
    severity = "FAILED" if run["status"] in _ENDED_BADLY or run["status"] == "FAILED_RECOVERABLE" else (
        "STALE" if run["stale"] else "BLOCKED")
    return {**run, "severity": severity, "advice": _advice(run)}


def _from_job(run: dict[str, Any]) -> dict[str, Any]:
    return {**run, "goal_id": None, "severity": "STALE" if run["stale"] else "FAILED",
            "advice": "CANCEL_JOB" if run["actions"] else "NEW_REQUEST"}


def _from_factory(run: dict[str, Any]) -> dict[str, Any]:
    unreadable = run["status"] == "UNREADABLE"
    return {**run, "project_id": None, "objective": run.get("goal") or run["id"], "actions": [],
            "severity": "FAILED" if unreadable else "UNKNOWN",
            "code": "RUN_STATE_UNREADABLE" if unreadable else run["status"],
            "advice": "FACTORY_FILES_DAMAGED" if unreadable else "FACTORY_TERMINAL"}


def _from_request(row: dict[str, Any]) -> dict[str, Any]:
    expired = bool(row["expired"])
    code = "APPROVAL_EXPIRED" if expired else "APPROVED_NOT_STARTED"
    return {**{key: value for key, value in row.items() if key != "expired"}, "kind": "PLAN" if row["goal_id"] else "REQUEST",
            "status": code, "code": code, "reason": None, "severity": "BLOCKED", "actions": [],
            "advice": "START_PLAN" if row["goal_id"] else "ASK_AGAIN" if expired else "START_REQUEST"}


def recovery_items(session: Session, factory: Path | None, project_id: str | None = None) -> dict[str, Any]:
    found = list_runs(session, project_id)
    old = {row["id"] for row in rows(session, _REPLACED, {"ended": sorted(_ENDED_BADLY), "days": RECENT_DAYS})}
    items = [_from_loop(run) for run in found["loops"]
             if run["stale"] or run["status"] in _WAITING or (run["status"] in _ENDED_BADLY and run["id"] not in old)]
    old_jobs = {row["id"] for row in rows(session, _OLD_JOBS, {"ended": sorted(_JOB_ENDED_BADLY), "days": RECENT_DAYS})}
    items += [_from_job(run) for run in found["jobs"] if run["stale"] or run["status"] == "BLOCKED"
              or (run["status"] in _JOB_ENDED_BADLY and run["id"] not in old_jobs)]
    stale = rows(session, _STALE_APPROVALS, {"project": project_id, "limit": _LISTED})
    unstarted = rows(session, _UNSTARTED, {"project": project_id, "days": RECENT_DAYS, "limit": _LISTED})
    items += [{**row, "kind": "PLAN", "status": "APPROVAL_EXPIRED", "code": "APPROVAL_EXPIRED", "reason": None,
               "severity": "BLOCKED", "actions": [], "advice": "NEW_PLAN"}
              for row in stale]
    items += [_from_request(row) for row in unstarted]
    truncated = found["truncated"] or max(len(stale), len(unstarted)) >= _LISTED
    if project_id is None:
        factory_runs = list_factory_runs(factory)
        truncated = truncated or factory_runs["truncated"]
        items += [_from_factory(run) for run in factory_runs["runs"]
                  if run["status"] in {"UNREADABLE", "STOPPED_OR_WORKING"}]
    return {"projection": "pados.work.recovery.v1", "authority": "PROJECTION_ONLY", "items": items,
            "truncated": truncated, "open_left_out": found["open_left_out"], "recent_days": RECENT_DAYS}
