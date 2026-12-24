# SPDX-License-Identifier: AGPL-3.0-only
"""Reading and closing the immutable plan snapshots (``project_plans``) of a goal."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control import service as control_service
from pados.project_goal import repository
from pados.project_goal.engine import assert_plan_transition
from pados.project_goal.schemas import PlanStatus
from pados.work_management.common import GoalLineage, record, rows

SNAPSHOT_SCHEMA = "pados.goal-plan.v1"
OPEN_PLANS = ("DRAFT", "PENDING_APPROVAL", "APPROVED", "ACTIVE", "AT_RISK")
# The loop marks a step PASSED when its command ran. Whether a check found the goal met is its standard output, one
# fixed document (worker/probes); the digest recorded for the job tells which one without reading a file.
UNRESOLVED = "UNRESOLVED"
_OUTCOME_SCHEMA = "pados.capability-outcome.v1"
_COMPLETE_DIGEST = hashlib.sha256(
    json.dumps({"schema_version": _OUTCOME_SCHEMA, "outcome": "COMPLETE"}, sort_keys=True).encode()).hexdigest()
_DONE_LOOPS = ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED_TERMINAL", "CANCELLED", "TIMED_OUT")


def goal_plans(session: Session, goal: GoalLineage) -> list[dict[str, Any]]:
    """Every plan made from this goal's tasks, newest first, with its approval, run and result decision as they are."""
    return plans_of(session, [str(row["id"]) for row in goal.versions])


def plans_of(session: Session, version_ids: Sequence[str]) -> list[dict[str, Any]]:
    """The plans of these goal versions, which may belong to different goals; newest first."""
    if not version_ids:
        return []
    found = rows(session, """
        SELECT p.*, g.version AS goal_version, a.id::text AS approval_ref, a.status AS approval_status,
               a.version AS approval_version, a.expires_at AS approval_expires_at, a.proposal_summary AS approval_summary,
               a.consumed_by_loop_id IS NOT NULL AS approval_used,
               (a.expires_at IS NOT NULL AND a.expires_at <= now()) AS approval_expired,
               l.id::text AS loop_id, l.status AS loop_status
        FROM project_plans p JOIN project_goals g ON g.id = p.project_goal_id
        LEFT JOIN control_approvals a ON a.id::text = p.task_graph->>'approval_id'
        LEFT JOIN LATERAL (SELECT id, status FROM task_loops
                           WHERE request_id::text = p.task_graph->>'request_id'
                           ORDER BY created_at DESC LIMIT 1) l ON true
        WHERE p.project_goal_id = ANY(CAST(:goals AS uuid[])) AND p.task_graph->>'schema' = :schema
        ORDER BY p.created_at DESC, g.version DESC, p.version DESC""",
                 {"goals": list(version_ids), "schema": SNAPSHOT_SCHEMA})
    steps = _step_states(session, [str(row["loop_id"]) for row in found if row["loop_id"]])
    results = _results(session, [str(row["loop_id"]) for row in found if row["loop_id"]])
    return [{**row, "steps_state": steps.get(str(row["loop_id"]), {}), "result": results.get(str(row["loop_id"]))}
            for row in found]


def _step_states(session: Session, loops: list[str]) -> dict[str, dict[int, str]]:
    """The status of each step; ``UNRESOLVED`` for a check that ran and did not find its goal met.

    A COMPLETED loop needs no look at the single checks: its last check covers the same project later and was COMPLETE.
    """
    found = rows(session, """
        SELECT l.id::text AS loop_id, s.sequence,
               CASE WHEN s.status = 'PASSED' AND l.status <> 'COMPLETED'
                     AND s.output_contract->>'pados_capability_outcome' = :schema
                     AND lower(COALESCE(output.sha256, '')) <> :complete THEN :unresolved ELSE s.status END AS status
        FROM task_loops l JOIN task_plan_steps s ON s.task_plan_id = l.active_plan_id
        LEFT JOIN LATERAL (
          SELECT a.sha256 FROM task_loop_iterations i
          JOIN worker_job_artifacts a ON a.job_id = i.job_id AND a.artifact_type = 'stdout'
          WHERE i.loop_id = l.id AND i.step_id = s.id ORDER BY i.iteration_number DESC, a.created_at DESC LIMIT 1
        ) output ON true
        WHERE l.id = ANY(CAST(:ids AS uuid[]))""",
                 {"ids": loops, "schema": _OUTCOME_SCHEMA, "complete": _COMPLETE_DIGEST,
                  "unresolved": UNRESOLVED}) if loops else []
    states: dict[str, dict[int, str]] = {}
    for row in found:
        states.setdefault(str(row["loop_id"]), {})[int(row["sequence"])] = str(row["status"])
    return states


def _results(session: Session, loops: list[str]) -> dict[str, str]:
    """WAITING, ACCEPTED or REJECTED per loop with a submitted result; only a recorded decision accepts."""
    found = rows(session, """
        SELECT c.loop_id::text AS loop_id, c.verification_status, d.decision FROM result_acceptance_candidates c
        LEFT JOIN result_acceptance_decisions d ON d.candidate_id = c.candidate_id
        WHERE c.loop_id = ANY(CAST(:ids AS uuid[])) ORDER BY c.created_at""", {"ids": loops}) if loops else []
    names = {"APPROVE": "ACCEPTED", "REJECT": "REJECTED"}
    return {str(row["loop_id"]): names.get(str(row["decision"]), "WAITING" if row["verification_status"] == "PASSED"
                                           else "VERIFICATION_FAILED") for row in found}


def has_open_run(plan: dict[str, Any]) -> bool:
    return bool(plan.get("loop_id")) and plan.get("loop_status") not in _DONE_LOOPS


def close_plan(session: Session, goal: GoalLineage, plan: dict[str, Any], status: str) -> None:
    """Close a plan that is not running; an approval nobody used yet is withdrawn with it."""
    assert_plan_transition(PlanStatus(str(plan["status"])), PlanStatus(status))
    repository.transition(session, "project_plans", str(plan["id"]), str(plan["status"]), status)
    approval_id = plan["task_graph"].get("approval_id") if isinstance(plan["task_graph"], dict) else None
    if approval_id:
        _withdraw_approval(session, str(approval_id), str(plan["id"]))
    record(session, goal, f"PROJECT_PLAN_{status}", {"plan_id": str(plan["id"]), "version": int(plan["version"])},
           f"plan-{status.lower()}:{plan['id']}")


def _withdraw_approval(session: Session, approval_id: str, plan_id: str) -> None:
    approval = session.execute(text("SELECT * FROM control_approvals WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                               {"id": approval_id}).mappings().one()
    if approval["consumed_by_loop_id"] is not None:
        return
    if approval["status"] in {"PENDING", "APPROVED"}:
        control_service.revoke_approval(session, approval_id, version=int(approval["version"]),
                                        reason="plan replaced or withdrawn", idempotency_key=f"plan-closed:{plan_id}")
