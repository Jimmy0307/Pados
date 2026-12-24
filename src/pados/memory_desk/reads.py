# SPDX-License-Identifier: AGPL-3.0-only
"""What the memory page shows of one project. The only thing a read can change is CURRENT to STALE (see freshness)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError, require_uuid
from pados.execution.context import redact
from pados.memory.freshness import check_source, checked_status
from pados.memory.retrieval import RetrievalRequest, search_memory
from pados.memory_desk.meaning import Meaning, joined
from pados.models.context_memory import MemoryType
from pados.runtime_plane.tokens import estimate_tokens
from pados.work_management.common import rows

STATES = ("CANDIDATE", "PROMOTED", "HUMAN_CONFIRMED", "CONFLICT_CANDIDATE", "SUPERSEDED", "REJECTED", "LEGACY_UNKNOWN")
CONTEXT_STATES = frozenset({"PROMOTED", "HUMAN_CONFIRMED"})  # what search_rows calls context_eligible
_PREVIEW = 600
_AUTHORITY = """
    FROM memory_records m
    LEFT JOIN LATERAL (SELECT * FROM memory_authority_events e WHERE e.memory_id = m.id
                       ORDER BY e.version DESC LIMIT 1) a ON true
    WHERE m.project_id = CAST(:p AS uuid)"""
_SELECT = """
    SELECT m.id::text AS id, m.project_id::text AS project_id, m.memory_type, m.title, m.content_summary, m.source_type,
           m.source_uri, m.source_hash, m.freshness_status, m.created_at, m.updated_at,
           COALESCE(a.authority_state, 'LEGACY_UNKNOWN') AS state, COALESCE(a.version, 0) AS version, a.origin_type,
           a.origin_actor_id, a.provider, a.model, a.evidence_ref, a.evidence_status, a.result_ref,
           a.run_id::text AS run_id, a.contract_id, m.supersedes_memory_id::text AS replaces_id""" + _AUTHORITY
_FILTER = """
      AND (CAST(:state AS text) IS NULL OR COALESCE(a.authority_state, 'LEGACY_UNKNOWN') = :state)
      AND (CAST(:freshness AS text) IS NULL OR m.freshness_status = :freshness)"""


@dataclass(frozen=True)
class Filter:
    query: str = ""
    state: str | None = None
    freshness: str | None = None
    limit: int = 50
    offset: int = 0


def load(session: Session, project_id: str, memory_id: str) -> dict[str, Any]:
    """One memory of this project; a memory of another project does not exist here."""
    found = rows(session, _SELECT + " AND m.id = CAST(:id AS uuid)",
                 {"p": require_uuid(project_id), "id": require_uuid(memory_id)})
    if not found:
        raise ProductControlError("MEMORY_NOT_FOUND", 404)
    return found[0]


def current_rows(session: Session, project_id: str, states: Sequence[str], limit: int) -> list[dict[str, Any]]:
    """The memories of a project in these states, newest first, with their sources compared."""
    found = rows(session, _SELECT + " AND a.authority_state = ANY(:states) ORDER BY m.created_at DESC, m.id LIMIT :limit",
                 {"p": require_uuid(project_id), "states": list(states), "limit": limit})
    return [_fresh(session, row) for row in found]


def decision_of(session: Session, project_id: str, source_uri: str) -> dict[str, Any] | None:
    """The ledger entry a decision memory was made from, and whether it still waits for an answer."""
    prefix, _, identity = source_uri.partition(":")
    if prefix != "decision":
        return None
    found = rows(session, """
        SELECT d.id::text AS id, d.status, d.status = 'PROPOSED' AND NOT EXISTS (
          SELECT 1 FROM memory_decisions later WHERE later.supersedes_decision_id = d.id) AS open
        FROM memory_decisions d WHERE d.id::text = :id AND d.project_id = CAST(:p AS uuid)""",
        {"id": identity, "p": project_id})
    return found[0] if found else None


def _view(session: Session, row: Mapping[str, Any], *, full: bool = False) -> dict[str, Any]:
    content = redact(str(row["content_summary"]))
    return {
        "id": row["id"], "type": row["memory_type"], "title": redact(str(row["title"])),
        "text": content if full else content[:_PREVIEW], "truncated": not full and len(content) > _PREVIEW,
        "state": row["state"], "version": int(row["version"]), "freshness": row["freshness_status"],
        "used_by_workers": row["state"] in CONTEXT_STATES and row["freshness_status"] == "CURRENT",
        "source_type": row["source_type"], "origin": {"type": row["origin_type"] or "UNKNOWN",
                                                      "actor": row["origin_actor_id"]},
        "model": row["model"], "tokens": estimate_tokens(f"{row['title']}\n{row['content_summary']}"),
        "replaces_id": row["replaces_id"], "created_at": row["created_at"], "updated_at": row["updated_at"],
        "decision": decision_of(session, str(row["project_id"]), str(row["source_uri"]))}


def _search_ids(session: Session, project_id: str, query: str) -> list[str]:
    found = search_memory(session, RetrievalRequest(
        project_id=project_id, query=query, purpose="memory-page", max_tokens=1,
        allowed_memory_types=tuple(item.value for item in MemoryType)))
    return [item.memory_id for item in found]


def _fresh(session: Session, row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "freshness_status": checked_status(
        session, memory_id=str(row["id"]), project_id=str(row["project_id"]), source_uri=str(row["source_uri"]),
        source_hash=row["source_hash"], status=str(row["freshness_status"]))}


def list_memories(session: Session, project_id: str, chosen: Filter, by_meaning: Meaning | None = None) -> dict[str, Any]:
    """With a query, ``by_meaning`` joins what the words find with what the local model finds related."""
    project = require_uuid(project_id)
    values: dict[str, Any] = {"p": project, "state": chosen.state, "freshness": chosen.freshness,
                              "limit": chosen.limit, "offset": chosen.offset}
    words: list[str] = []
    counts = {str(row["state"]): int(row["n"]) for row in rows(
        session, "SELECT COALESCE(a.authority_state, 'LEGACY_UNKNOWN') AS state, count(*) AS n" + _AUTHORITY
        + " GROUP BY 1", values)}
    if chosen.query.strip():
        words = _search_ids(session, project, chosen.query)
        ids = joined(session, project, words, by_meaning) if by_meaning else words
        found = {str(row["id"]): row for row in rows(
            session, _SELECT + _FILTER + " AND m.id::text = ANY(:ids)", {**values, "ids": ids})}
        matching = [found[item] for item in ids if item in found]
        total, page = len(matching), matching[chosen.offset:chosen.offset + chosen.limit]
    else:
        total = int(rows(session, "SELECT count(*) AS n" + _AUTHORITY + _FILTER, values)[0]["n"])
        page = rows(session, _SELECT + _FILTER + " ORDER BY m.created_at DESC, m.id LIMIT :limit OFFSET :offset", values)
    by_words = frozenset(words)
    return {"memories": [{**_view(session, _fresh(session, row)),
                          **({"by": "WORDS" if str(row["id"]) in by_words else "MEANING"} if chosen.query.strip() else {})}
                         for row in page], "total": total, "counts": counts,
            "limit": chosen.limit, "offset": chosen.offset}


def _replaced(session: Session, project_id: str, row: Mapping[str, Any]) -> dict[str, Any] | None:
    if row["replaces_id"] is None:
        return None
    old = load(session, project_id, str(row["replaces_id"]))
    return {"id": old["id"], "title": redact(str(old["title"])), "text": redact(str(old["content_summary"])),
            "state": old["state"], "version": int(old["version"])}


def memory_detail(session: Session, project_id: str, memory_id: str) -> dict[str, Any]:
    row = _fresh(session, load(session, project_id, memory_id))
    history = rows(session, """
        SELECT version, authority_state AS state, actor_type, actor_id, promotion_gate AS gate, promotion_reason AS reason,
               superseded_by_memory_id::text AS replaced_by, created_at
        FROM memory_authority_events WHERE memory_id = CAST(:id AS uuid) ORDER BY version""", {"id": row["id"]})
    state = check_source(session, project_id=str(row["project_id"]), source_uri=str(row["source_uri"]),
                         source_hash=row["source_hash"])
    return {
        "memory": {**_view(session, row, full=True), "replaces": _replaced(session, project_id, row)},
        "history": [{**event, "reason": redact(str(event["reason"])) if event["reason"] else None} for event in history],
        "source_state": state.value,
        "evidence": {"source": row["source_uri"], "source_hash": row["source_hash"], "evidence": row["evidence_ref"],
                     "status": row["evidence_status"] or "UNKNOWN", "result": row["result_ref"], "run": row["run_id"],
                     "contract": row["contract_id"], "provider": row["provider"]}}
