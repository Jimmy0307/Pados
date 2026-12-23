# SPDX-License-Identifier: AGPL-3.0-only
"""What a person can do on the memory page. Every change is one call of ``pados.memory.service``.

The checks made here before the call are those the service leaves to its caller: that the memory, and the one it
replaces, belong to the project in the path, that the text is clean, and that a proposed decision is answered in the
decision ledger instead of by confirming its text.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError, require_uuid
from pados.memory import freshness, repository, service
from pados.memory.security import assert_memory_content
from pados.memory_desk import reads
from pados.work_management.common import clean_text

T = TypeVar("T")
GATE = "memory-page"
IN_FORCE = frozenset({"PROMOTED", "HUMAN_CONFIRMED", "CONFLICT_CANDIDATE"})
_CODE = re.compile(r"[A-Z][A-Z0-9_]+")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NewNote(_Body):
    title: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=6000)
    kind: Literal["semantic", "procedural", "episodic"] = "semantic"
    replaces: UUID | None = None
    idempotency_key: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")


class DecisionProposal(_Body):
    question: str = Field(min_length=1, max_length=300)
    decision: str = Field(min_length=1, max_length=3000)
    reason: str = Field(min_length=1, max_length=3000)


class Answer(_Body):
    approve: bool
    reason: str = Field(min_length=1, max_length=3000)


class ConfirmMemory(_Body):
    version: int = Field(ge=1)
    replaced_version: int | None = Field(default=None, ge=1)


class DeclineMemory(_Body):
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=1000)


class RetireMemory(_Body):
    version: int = Field(ge=1)


def _clean(value: str, limit: int, *, lines: bool = True) -> str:
    cleaned = clean_text(value, limit=limit, code="MEMORY_TEXT_INVALID", required=True, lines=lines)
    try:
        assert_memory_content(cleaned, field_name="text")
    except ValueError as exc:
        raise ProductControlError("MEMORY_TEXT_NOT_ALLOWED", 422) from exc
    return cleaned


def _governed(call: Callable[[], T]) -> T:
    """The service refuses with ``ValueError``; its closed codes pass through, any other text does not."""
    try:
        return call()
    except PermissionError as exc:
        raise ProductControlError("MEMORY_NOT_FOUND", 404) from exc
    except ValueError as exc:
        code = str(exc)
        raise ProductControlError(code if _CODE.fullmatch(code) else "MEMORY_CHANGE_REFUSED", 409) from exc


def _locked(session: Session, project_id: str, memory_id: str) -> dict[str, Any]:
    """The memory of this project with its latest state, after waiting for any other change of it."""
    row = reads.load(session, project_id, memory_id)
    repository.get_current_authority(session, memory_id=str(row["id"]), lock=True)
    return reads.load(session, project_id, memory_id)


def _in_force(row: dict[str, Any], version: int | None = None, stale: str = "STALE_CANDIDATE") -> None:
    if row["state"] not in IN_FORCE:
        raise ProductControlError("MEMORY_NOT_IN_FORCE", 409)
    if version is not None and int(row["version"]) != version:
        raise ProductControlError(stale, 409)


def propose_text(session: Session, project_id: str, *, title: str, body: str, kind: str, replaces: str | None,
                 operation_key: str, source_type: str, source_uri: str, actor: str) -> str:
    """A CANDIDATE memory in a person's own words; the same key with other words is refused."""
    title, body = _clean(title, 300, lines=False), _clean(body, 6000)
    if replaces is not None:
        _in_force(_locked(session, project_id, replaces))
    memory = _governed(lambda: service.add_memory_record(
        session, project_id=project_id, memory_type=kind, title=title, content_summary=body, source_type=source_type,
        source_uri=source_uri, origin_type="HUMAN", actor_type="HUMAN", actor_id=actor, supersedes_memory_id=replaces,
        operation_key=operation_key))
    kept = reads.load(session, project_id, memory)
    if (kept["title"], kept["content_summary"], kept["memory_type"], kept["replaces_id"]) != (title, body, kind, replaces):
        raise ProductControlError("IDEMPOTENCY_KEY_CONFLICT", 409)
    return memory


def add_note(session: Session, project_id: str, payload: NewNote, *, actor: str) -> str:
    project = require_uuid(project_id)
    return propose_text(
        session, project, title=payload.title, body=payload.text, kind=payload.kind,
        replaces=str(payload.replaces) if payload.replaces else None, source_type="person_note",
        operation_key=f"desk-note:{project}:{payload.idempotency_key}", source_uri=f"person:{actor}", actor=actor)


def propose_decision(session: Session, project_id: str, payload: DecisionProposal, *, evidence: str | None = None) -> str:
    """A PROPOSED entry of the decision ledger. The same open proposal is not written twice."""
    project = require_uuid(project_id)
    question = _clean(payload.question, 300, lines=False)
    decision, reason = _clean(payload.decision, 3000), _clean(payload.reason, 3000)
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('decision-proposal:' || :p, 0))"), {"p": project})
    same = session.execute(text("""
        SELECT d.id::text FROM memory_decisions d
        WHERE d.project_id = CAST(:p AS uuid) AND d.status = 'PROPOSED' AND d.question = :q AND d.decision = :d
          AND d.rationale = :r AND NOT EXISTS (SELECT 1 FROM memory_decisions l WHERE l.supersedes_decision_id = d.id)
        LIMIT 1"""), {"p": project, "q": question, "d": decision, "r": reason}).scalar_one_or_none()
    if same is not None:
        return str(same)
    return _governed(lambda: service.record_decision(
        session, project_id=project, run_id=None, decision_type="project", question=question, decision=decision,
        rationale=reason, status="PROPOSED", evidence_uri=evidence))


def _close_text_of(session: Session, project_id: str, decision_id: str, reason: str, actor: str) -> None:
    """The candidate text of a proposal that was answered, or of an answer that said no, is not left to confirm."""
    for found in session.execute(text(
            "SELECT id::text FROM memory_records WHERE project_id = CAST(:p AS uuid) AND source_uri = :uri"),
            {"p": project_id, "uri": f"decision:{decision_id}"}).scalars().all():
        row = _locked(session, project_id, str(found))
        if row["state"] == "CANDIDATE":
            _governed(lambda row=row: service.reject_memory(  # type: ignore[misc]
                session, memory_id=str(row["id"]), project_id=project_id, expected_authority_version=int(row["version"]),
                actor_type="HUMAN", actor_id=actor, promotion_gate=GATE, reason=reason))


def answer_decision(session: Session, project_id: str, decision_id: str, payload: Answer, *, actor: str) -> str:
    project, decision = require_uuid(project_id), require_uuid(decision_id)
    if reads.decision_of(session, project, f"decision:{decision}") is None:
        raise ProductControlError("DECISION_NOT_FOUND", 404)
    reason = _clean(payload.reason, 3000)
    answer = _governed(lambda: service.answer_proposed_decision(
        session, decision, approve=payload.approve, rationale=reason, decided_by=actor))
    _close_text_of(session, project, decision, f"answered by decision {answer}", actor)
    if not payload.approve:
        _close_text_of(session, project, answer, "the decision was declined", actor)
    return answer


def confirm(session: Session, project_id: str, memory_id: str, payload: ConfirmMemory, *, actor: str) -> dict[str, Any]:
    row = _locked(session, project_id, memory_id)
    if str(row["source_uri"]).startswith("decision:"):
        raise ProductControlError("MEMORY_IS_A_DECISION", 409)
    if row["replaces_id"] is not None and row["state"] == "CANDIDATE":
        _in_force(_locked(session, project_id, str(row["replaces_id"])), payload.replaced_version,
                  "STALE_SUPERSEDED_MEMORY")
    return _governed(lambda: service.promote_memory(
        session, memory_id=str(row["id"]), project_id=str(row["project_id"]), expected_authority_version=payload.version,
        authority_state="HUMAN_CONFIRMED", actor_type="HUMAN", actor_id=actor, promotion_gate=GATE,
        promotion_reason="confirmed on the memory page", expected_superseded_version=payload.replaced_version))


def decline(session: Session, project_id: str, memory_id: str, payload: DeclineMemory, *, actor: str) -> dict[str, Any]:
    row = _locked(session, project_id, memory_id)
    decision = reads.decision_of(session, str(row["project_id"]), str(row["source_uri"]))
    if decision is not None and decision["open"]:
        raise ProductControlError("MEMORY_IS_A_DECISION", 409)
    reason = _clean(payload.reason, 1000)
    return _governed(lambda: service.reject_memory(
        session, memory_id=str(row["id"]), project_id=str(row["project_id"]), expected_authority_version=payload.version,
        actor_type="HUMAN", actor_id=actor, promotion_gate=GATE, reason=reason))


def retire(session: Session, project_id: str, memory_id: str, payload: RetireMemory) -> None:
    """Out of force without a replacement. The text and its history stay."""
    row = _locked(session, project_id, memory_id)
    _in_force(row, payload.version)
    _governed(lambda: service.deprecate_memory(session, memory_id=str(row["id"])))


def check(session: Session, project_id: str) -> dict[str, int]:
    return freshness.check_project(session, require_uuid(project_id))
