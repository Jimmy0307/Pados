# SPDX-License-Identifier: AGPL-3.0-only
"""What a person can really do about a run, from the TaskLoop's own rules, and who may do it.

An action is listed only when the backend route exists and the state allows it. ``authority`` says what the route
asks for: SESSION (a paired browser may) or CONTROL_TOKEN (pause and resume; see ``identity.scopes`` for the reason).
"""
from __future__ import annotations

from typing import Any

TERMINAL = ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED_TERMINAL", "CANCELLED", "TIMED_OUT")
RESUMABLE = ("PAUSED", "WAITING_HUMAN", "FAILED_RECOVERABLE")
# Resuming can not help: the next step would stop for the same reason, so only a new plan goes on.
NEEDS_NEW_PLAN = frozenset({
    "APPROVAL_EXPIRED", "APPROVAL_REVOKED", "APPROVAL_CONSUMED", "APPROVAL_NOT_APPROVED", "ITERATION_LIMIT_REACHED",
    "TASK_ENVELOPE_SCOPE_VERSION_UNAVAILABLE_OR_STALE", "NO_STEP_CAN_RUN",
})
_CODE_OF_REASON = {
    "max iterations exhausted": "ITERATION_LIMIT_REACHED",
    "worker failure limit exceeded": "WORKER_FAILURE_LIMIT_REACHED",
    "negative progress threshold reached": "PROGRESS_WENT_BACKWARDS",
    "no-progress threshold reached": "NO_PROGRESS",
    "validation failed": "STEP_VALIDATION_FAILED",
    "blocked step requires human review": "STEP_BLOCKED",
    "external dependency missing": "EXTERNAL_DEPENDENCY_MISSING",
    "scope change requires approval": "SCOPE_CHANGED",
    "approval expired": "APPROVAL_EXPIRED",
    "residual plan amendment requires renewed approval": "PLAN_AMENDMENT_NEEDS_APPROVAL",
    "no ready step; dependencies or failed work remain": "NO_STEP_CAN_RUN",
    "security boundary violation": "SECURITY_BOUNDARY_VIOLATION",
}


def cause_code(status: str, reason: str | None, job_error: str | None) -> str:
    """A stable code for why a loop stopped; the job's own error code is the most precise one."""
    known = _CODE_OF_REASON.get(reason or "")
    if known in NEEDS_NEW_PLAN:
        return str(known)
    if job_error:
        return job_error
    if known:
        return known
    if reason and reason.replace("_", "").isalnum() and reason == reason.upper():
        return reason
    return {"PAUSED": "PAUSED_BY_OPERATOR", "TIMED_OUT": "EXECUTION_TIME_LIMIT_REACHED"}.get(status, status)


def _action(name: str, path: str, authority: str = "SESSION") -> dict[str, Any]:
    return {"id": name, "method": "POST", "path": path, "authority": authority}


def loop_actions(loop_id: str, status: str, *, code: str = "", stale: bool = False,
                 files: bool = False) -> list[dict[str, Any]]:
    base = f"/control/loops/{loop_id}"
    if status in TERMINAL:
        return []
    found: list[dict[str, Any]] = []
    if status == "READY":
        found.append(_action("start", f"{base}/start"))
    if status == "RUNNING":
        # A step first settles a job that ran out of time, so on a silent loop it is the way to reconcile.
        found.append(_action("reconcile" if stale else "step", f"{base}/step"))
        found.append(_action("pause", f"{base}/pause", "CONTROL_TOKEN"))
    if status == "WAITING_HUMAN" and files:  # the tool made files and has a remark: see it, end the run, keep them
        found.append(_action("close", f"{base}/close"))
    if status in RESUMABLE and code not in NEEDS_NEW_PLAN:
        found.append(_action("resume", f"{base}/resume", "CONTROL_TOKEN"))
    return [*found, _action("cancel", f"{base}/cancel")]


def job_actions(job_id: str, status: str) -> list[dict[str, Any]]:
    active = status in {"ROUTED", "QUEUED", "RUNNING", "VALIDATING", "READY_FOR_ROUTING", "ROUTING"}
    return [_action("cancel", f"/control/jobs/{job_id}/cancel")] if active else []
