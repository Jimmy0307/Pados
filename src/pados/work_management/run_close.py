# SPDX-License-Identifier: AGPL-3.0-only
"""A person has seen what is missing in a waiting run and closes it with its files.

A tool that made its files but left a gap leaves the run in WAITING_HUMAN, and a project has one unfinished run. The
way out that the loop already has is its governed cancel; this route is that same cancel, with a record of what the
person saw. It is no new state and no success: the loop ends as CANCELLED, so nothing can be submitted for acceptance.
The files stay where they are, checked against their digests at each read.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.loop import service as loop_service
from pados.work_management.common import WorkRefused, rows
from pados.worker.step_inputs import OUTPUT_PREFIX

EVENT = "RUN_CLOSED_FILES_KEPT"
_FILES = """
    SELECT DISTINCT a.artifact_type, lower(a.sha256) AS sha256 FROM task_loop_iterations i
    JOIN worker_job_artifacts a ON a.job_id = i.job_id
    WHERE i.loop_id = CAST(:id AS uuid) AND a.artifact_type LIKE 'output:%' ORDER BY 1, 2"""


def close_seen(session: Session, loop_id: str) -> dict[str, Any]:
    """Pressing twice gives the same answer. The loop's row is locked, so a resume cannot come in between."""
    found = rows(session, "SELECT id::text AS id, project_id::text AS project_id, status FROM task_loops "
                          "WHERE id = CAST(:id AS uuid) FOR UPDATE", {"id": loop_id})
    if not found:
        raise WorkRefused("RUN_IS_UNKNOWN", 404)
    if rows(session, "SELECT 1 AS found FROM task_loop_events WHERE loop_id = CAST(:id AS uuid) AND event_type = :event",
            {"id": loop_id, "event": EVENT}):
        return loop_service.get_loop(session, loop_id)
    if found[0]["status"] != "WAITING_HUMAN":
        raise WorkRefused("RUN_IS_NOT_WAITING")
    files = rows(session, _FILES, {"id": loop_id})
    if not files:
        raise WorkRefused("RUN_HAS_NO_FILES")
    seen = {"decided_by": "PERSON", "files": [
        {"name": str(row["artifact_type"]).removeprefix(OUTPUT_PREFIX), "sha256": row["sha256"]} for row in files]}
    session.execute(text("INSERT INTO task_loop_events(loop_id, project_id, event_type, payload_json) VALUES "
                         "(CAST(:id AS uuid), CAST(:project AS uuid), :event, CAST(:payload AS jsonb))"),
                    {"id": loop_id, "project": found[0]["project_id"], "event": EVENT, "payload": json.dumps(seen)})
    return loop_service.cancel_loop(session, loop_id)
