# SPDX-License-Identifier: AGPL-3.0-only
"""Step 9 of the loop, "write memory": an accepted result proposes one CANDIDATE memory with its evidence.

The proposal is made after the acceptance is committed, in its own transaction. If it fails, the acceptance stands:
the result is then listed as "accepted, without a memory" (worked out from the records, so also after a crash) and can
be proposed again. The operation key holds the candidate id, so a result never makes two memories.

The text states only what the records say: what was asked, which goals the run reported and who accepted it. It
contains no worker output (MODEL OUTPUT != TRUTH), and a person still has to confirm it before a worker is given it.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError
from pados.db.relations import relation_visible
from pados.logging_config import get_logger
from pados.loop import acceptance
from pados.memory import service
from pados.memory.freshness import RESULT_PREFIX
from pados.models.context_memory import SourceTrustLevel
from pados.work_protocol.models import ResultCandidate

SOURCE_TYPE = "accepted_result"
ACTOR = "pados:accepted-result"
_LIMIT = 100
_RECEIPTS_SHOWN = 20
_LOG = get_logger("pados.memory.desk")


def operation_key(candidate_id: str) -> str:
    return f"accepted-result:{candidate_id}"


def _summary(row: Mapping[str, Any], state: acceptance.LoopTaskState, title: str, receipt_id: str) -> str:
    states = {goal: name for result in state.results for name, goals in (
        ("complete", result.completed_goals), ("partial", result.partial_goals),
        ("unresolved", result.unresolved_goals), ("blocked", result.blocked_goals),
        ("rejected", result.rejected_goals)) for goal in goals}
    lines = [f"Request: {title}", "Goals of the run, as recorded:"]
    lines += [f"- {goal.title}: {states.get(goal.goal_id, 'no result')}" for goal in state.envelope.normalized_goals[:30]]
    receipts = sorted(state.receipts)
    lines += [f"Accepted by {row['decided_by']} at {row['decided_at']}.",
              f"Result receipt: {receipt_id}", f"Run: {row['loop_ref']}",
              f"Execution receipts ({len(receipts)}): {', '.join(receipts[:_RECEIPTS_SHOWN])}"]
    return "\n".join(line[:600] for line in lines)[:4000]


def propose(session: Session, candidate_id: str, *, receipt_id: str) -> str:
    """The CANDIDATE memory of one accepted result; the caller has seen that the acceptance is committed."""
    row = acceptance.candidate_row(session, candidate_id=candidate_id)
    if row is None:
        raise ProductControlError("RESULT_NOT_FOUND", 404)
    if row["decision"] != "APPROVE":
        raise ProductControlError("RESULT_NOT_ACCEPTED", 409)
    candidate = ResultCandidate.model_validate(row["candidate_json"])
    if candidate.content_hash != row["candidate_digest"]:
        raise ProductControlError("RESULT_CANDIDATE_EVIDENCE_TAMPERED", 409)
    state = acceptance.load_loop_task_state(session, str(row["loop_ref"]))
    title = str(session.execute(text("SELECT title FROM control_work_requests WHERE id = CAST(:id AS uuid)"),
                                {"id": str(row["request_id"])}).scalar_one())
    return service.add_memory_record(
        session, project_id=str(row["project_ref"]), memory_type="episodic", title=f"Accepted result: {title}"[:300],
        content_summary=_summary(row, state, title, receipt_id), source_type=SOURCE_TYPE,
        source_uri=f"{RESULT_PREFIX}{candidate_id}", source_hash=str(row["candidate_digest"]),
        source_trust_level=SourceTrustLevel.OBSERVED.value, origin_type="SYSTEM", actor_type="SYSTEM", actor_id=ACTOR,
        result_ref=f"result-receipt:{receipt_id}", evidence_ref=f"task-loop:{row['loop_ref']}",
        evidence_status="PROVIDED", contract_id=str(row["task_id"]), operation_key=operation_key(candidate_id))


def after_acceptance(engine: Engine, candidate_id: str, commit: Mapping[str, Any]) -> str | None:
    """Called once the acceptance is committed. Never raises: the acceptance does not depend on the memory."""
    if commit.get("status") != "COMMITTED":
        return None
    try:
        with Session(engine) as session, session.begin():
            return propose(session, candidate_id, receipt_id=str(commit["result_receipt_id"]))
    except Exception as exc:  # noqa: BLE001 - visible as "accepted, without a memory", with a retry
        _LOG.warning("memory.accepted_result.not_proposed", error=type(exc).__name__)
        return None


def committed_receipt(settings: Any, candidate_id: str) -> str:
    """The sealed receipt of a committed acceptance, read from the proof database; refused when there is none."""
    from pados.config import lane_settings
    from pados.state_proof.service import build_proof_engine

    proof, operational = str(settings.product_database_name), str(settings.operational_database_name)
    if not proof or proof == operational:
        raise ProductControlError("PROOF_DB_UNCONFIGURED", 503)
    engine = build_proof_engine(lane_settings(settings, proof).database_url)
    try:
        with Session(engine) as session:
            found = session.execute(text(
                "SELECT r.id::text FROM state_proof_results r JOIN state_proof_commits c ON c.result_id = r.id "
                "WHERE r.operation_id = :op AND c.status = 'COMMITTED' LIMIT 1"),
                {"op": acceptance.acceptance_operation_id(candidate_id)}).scalar_one_or_none()
    except SQLAlchemyError as exc:
        raise ProductControlError("PROOF_DB_UNAVAILABLE", 503) from exc
    finally:
        engine.dispose()
    if found is None:
        raise ProductControlError("RESULT_NOT_COMMITTED", 409)
    return str(found)


def accepted_without_memory(session: Session, project_id: str) -> list[dict[str, Any]]:
    """Results a person accepted for which no memory was proposed, newest first."""
    if not relation_visible(session, "result_acceptance_candidates"):
        return []
    rows = session.execute(text("""
        SELECT c.candidate_id, c.loop_id::text AS loop_id, r.title, d.decided_at
        FROM result_acceptance_candidates c
        JOIN result_acceptance_decisions d ON d.candidate_id = c.candidate_id AND d.decision = 'APPROVE'
        JOIN control_work_requests r ON r.id = c.request_id
        WHERE c.project_id = CAST(:p AS uuid) AND NOT EXISTS (
          SELECT 1 FROM memory_authority_events e WHERE e.operation_key = 'accepted-result:' || c.candidate_id)
        ORDER BY d.decided_at DESC LIMIT :limit"""), {"p": project_id, "limit": _LIMIT}).mappings()
    return [dict(row) for row in rows]


def propose_again(session: Session, settings: Any, project_id: str, candidate_id: str) -> str:
    row = acceptance.candidate_row(session, candidate_id=candidate_id)
    if row is None or str(row["project_ref"]) != project_id:
        raise ProductControlError("RESULT_NOT_FOUND", 404)
    return propose(session, candidate_id, receipt_id=committed_receipt(settings, candidate_id))
