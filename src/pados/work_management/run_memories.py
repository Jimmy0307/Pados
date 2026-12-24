# SPDX-License-Identifier: AGPL-3.0-only
"""The memories of one run: which ones the model really got, and the candidate its accepted result proposed.

PROJECTION ONLY. The candidate is not a memory yet: a person confirms or refuses it on the memory page, with a control
token as before.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session

from pados.db.relations import relation_visible
from pados.memory.search_rows import MEANING_REASON
from pados.work_management.common import WorkRefused, rows

_JOBS = """
    SELECT i.iteration_number, s.title AS step, j.usage_metadata
    FROM task_loop_iterations i JOIN worker_jobs j ON j.id = i.job_id LEFT JOIN task_plan_steps s ON s.id = i.step_id
    WHERE i.loop_id = CAST(:loop AS uuid) ORDER BY i.iteration_number"""
_SEARCH = """
    SELECT DISTINCT ON (i.iteration_number) i.iteration_number, e.payload_json->'memory_search' AS search
    FROM task_loop_iterations i JOIN worker_job_events e ON e.job_id = i.job_id AND e.event_type = 'JOB_CREATED'
    WHERE i.loop_id = CAST(:loop AS uuid) ORDER BY i.iteration_number, e.sequence_number"""
_REASONS = """
    SELECT i.iteration_number, p.authority_event_id::text AS event, p.reason FROM task_loop_iterations i
    JOIN worker_jobs j ON j.id = i.job_id JOIN context_packet_items p ON p.context_packet_id = j.context_packet_id
    WHERE i.loop_id = CAST(:loop AS uuid) AND p.reason = :meaning"""
_EVENTS = """
    SELECT e.id::text AS event, e.memory_id::text AS memory_id FROM memory_authority_events e
    JOIN task_loops l ON l.project_id = e.project_id
    WHERE l.id = CAST(:loop AS uuid) AND e.id = ANY(CAST(:events AS uuid[]))"""
_OFFERED = """
    SELECT m.id::text AS memory_id, m.title, m.content_summary, first.evidence_ref, first.result_ref,
           (SELECT last.authority_state FROM memory_authority_events last WHERE last.memory_id = m.id
            ORDER BY last.version DESC LIMIT 1) AS authority_state
    FROM result_acceptance_candidates c
    JOIN memory_authority_events first ON first.operation_key = 'accepted-result:' || c.candidate_id
    JOIN memory_records m ON m.id = first.memory_id AND m.project_id = c.project_id
    WHERE c.loop_id = CAST(:loop AS uuid) ORDER BY m.created_at DESC LIMIT 1"""


def _given(job: Mapping[str, Any]) -> list[dict[str, str]]:
    usage = job["usage_metadata"]
    listed = usage.get("memories_used") if isinstance(usage, dict) else None
    return [{"title": str(item.get("title", "")), "event": str(item.get("authority_event_id", ""))}
            for item in listed or [] if isinstance(item, dict)]


def _step(job: Mapping[str, Any], given: list[dict[str, str]], known: Mapping[str, str], by_meaning: set[tuple[int, str]],
          search: Mapping[str, Any] | None) -> dict[str, Any]:
    """``search``: how the memories of this step were looked for; None for a step from before this was recorded."""
    number = int(job["iteration_number"])
    return {"step": str(job["step"] or ""), "iteration": number, "search": dict(search) if search else None,
            "memories": [{"title": item["title"], "memory_id": known.get(item["event"]),
                          "by": "MEANING" if (number, item["event"]) in by_meaning else "WORDS"} for item in given]}


def of_run(session: Session, loop_id: str) -> dict[str, Any]:
    found = rows(session, "SELECT project_id::text AS project_id FROM task_loops WHERE id = CAST(:loop AS uuid)", {"loop": loop_id})
    if not found:
        raise WorkRefused("LOOP_NOT_FOUND", 404)
    steps = [(job, _given(job)) for job in rows(session, _JOBS, {"loop": loop_id})]
    events = sorted({item["event"] for _, given in steps for item in given})
    known = {row["event"]: row["memory_id"] for row in rows(session, _EVENTS, {"loop": loop_id, "events": events})} if events else {}
    looked = {int(row["iteration_number"]): row["search"] for row in rows(session, _SEARCH, {"loop": loop_id})}
    by_meaning = {(int(row["iteration_number"]), row["event"])
                  for row in rows(session, _REASONS, {"loop": loop_id, "meaning": MEANING_REASON})}
    used = [_step(job, given, known, by_meaning, looked.get(int(job["iteration_number"]))) for job, given in steps if given]
    offered = rows(session, _OFFERED, {"loop": loop_id}) if relation_visible(session, "result_acceptance_candidates") else []
    return {"project_id": found[0]["project_id"], "used": used, "offered": dict(offered[0]) if offered else None}
