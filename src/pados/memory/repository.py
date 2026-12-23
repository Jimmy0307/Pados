# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.retrieval.indexer import mock_embedding, sha256_bytes


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def normalize_root(path: Path) -> str:
    return str(path.resolve())


def get_project_root(session: Session, project_id: str) -> Path:
    root = session.execute(
        text("SELECT canonical_root FROM context_project_registry WHERE project_id = :project_id"),
        {"project_id": project_id},
    ).scalar_one()
    return Path(str(root)).resolve()


def register_context_project(
    session: Session,
    *,
    project_id: str,
    canonical_root: Path,
    classification: str,
) -> None:
    resolved = normalize_root(canonical_root)
    existing = session.execute(
        text(
            """
            SELECT project_id FROM context_project_registry
            WHERE canonical_root = :canonical_root AND project_id <> CAST(:project_id AS uuid)
            """
        ),
        {"canonical_root": resolved, "project_id": project_id},
    ).scalar()
    if existing is not None:
        raise ValueError("duplicate canonical root rejected")
    session.execute(
        text(
            """
            INSERT INTO context_project_registry
              (project_id, canonical_root, classification, status, last_verified_at)
            VALUES
              (CAST(:project_id AS uuid), :canonical_root, :classification, 'active', now())
            ON CONFLICT (project_id)
            DO UPDATE SET
              classification = EXCLUDED.classification,
              last_verified_at = now(),
              updated_at = now()
            WHERE context_project_registry.canonical_root = EXCLUDED.canonical_root
            """
        ),
        {"project_id": project_id, "canonical_root": resolved, "classification": classification},
    )
    session.execute(
        text(
            """
            UPDATE projects
            SET classification = :classification, last_verified_at = now(), updated_at = now()
            WHERE id = CAST(:project_id AS uuid)
            """
        ),
        {"project_id": project_id, "classification": classification},
    )


def register_source(
    session: Session,
    *,
    project_id: str,
    source_type: str,
    source_uri: str,
    canonical_path: str | None,
    source_hash: str | None,
    verification_status: str,
    freshness_status: str,
    trust_level: str,
    metadata: dict[str, Any] | None = None,
) -> str:
    source_id = session.execute(
        text(
            """
            INSERT INTO context_sources
              (project_id, source_type, source_uri, canonical_path, source_hash,
               verification_status, freshness_status, trust_level, metadata)
            VALUES
              (CAST(:project_id AS uuid), :source_type, :source_uri, :canonical_path, :source_hash,
               :verification_status, :freshness_status, :trust_level, CAST(:metadata AS jsonb))
            ON CONFLICT (project_id, source_uri)
            DO UPDATE SET
              source_type = EXCLUDED.source_type,
              canonical_path = EXCLUDED.canonical_path,
              source_hash = EXCLUDED.source_hash,
              verification_status = EXCLUDED.verification_status,
              freshness_status = EXCLUDED.freshness_status,
              trust_level = EXCLUDED.trust_level,
              metadata = EXCLUDED.metadata,
              updated_at = now()
            RETURNING id
            """
        ),
        {
            "project_id": project_id,
            "source_type": source_type,
            "source_uri": source_uri,
            "canonical_path": canonical_path,
            "source_hash": source_hash,
            "verification_status": verification_status,
            "freshness_status": freshness_status,
            "trust_level": trust_level,
            "metadata": _json(metadata or {}),
        },
    ).scalar_one()
    return str(source_id)


def insert_memory(
    session: Session,
    *,
    project_id: str,
    memory_type: str,
    title: str,
    content_summary: str,
    source_type: str,
    source_uri: str,
    source_hash: str | None,
    source_trust_level: str,
    verification_status: str,
    freshness_status: str,
    importance: int,
    retrieval_priority: int,
    supersedes_memory_id: str | None = None,
) -> str:
    embedding = mock_embedding(f"{title}\n{content_summary}")
    memory_id = session.execute(
        text(
            """
            INSERT INTO memory_records
              (project_id, memory_type, title, content_summary, source_type, source_uri,
               source_hash, source_trust_level, verification_status, freshness_status,
               importance, retrieval_priority, supersedes_memory_id, embedding)
            VALUES
              (CAST(:project_id AS uuid), :memory_type, :title, :content_summary, :source_type,
               :source_uri, :source_hash, :source_trust_level, :verification_status,
               :freshness_status, :importance, :retrieval_priority,
               CAST(:supersedes_memory_id AS uuid), CAST(:embedding AS vector))
            RETURNING id
            """
        ),
        {
            "project_id": project_id,
            "memory_type": memory_type,
            "title": title,
            "content_summary": content_summary,
            "source_type": source_type,
            "source_uri": source_uri,
            "source_hash": source_hash,
            "source_trust_level": source_trust_level,
            "verification_status": verification_status,
            "freshness_status": freshness_status,
            "importance": importance,
            "retrieval_priority": retrieval_priority,
            "supersedes_memory_id": supersedes_memory_id,
            "embedding": embedding,
        },
    ).scalar_one()
    return str(memory_id)


def get_current_authority(
    session: Session,
    *,
    memory_id: str,
    lock: bool = False,
) -> dict[str, Any] | None:
    if lock:
        session.execute(
            text(
                "SELECT id FROM memory_records WHERE id = CAST(:memory_id AS uuid) FOR UPDATE"
            ),
            {"memory_id": memory_id},
        ).scalar_one_or_none()
    row = session.execute(
        text(
            """
            SELECT id, memory_id, project_id, version, authority_state,
                   origin_type, origin_actor_type, origin_actor_id,
                   actor_type, actor_id, source_ref, evidence_ref, evidence_status,
                   result_ref, run_id, provider, model, runtime, contract_id,
                   promotion_gate, promotion_reason, supersedes_memory_id,
                   superseded_by_memory_id, previous_event_id, operation_key, created_at
            FROM memory_authority_events
            WHERE memory_id = CAST(:memory_id AS uuid)
            ORDER BY version DESC
            LIMIT 1
            """
        ),
        {"memory_id": memory_id},
    ).mappings().first()
    return dict(row) if row is not None else None


def get_authority_event_by_operation(session: Session, *, operation_key: str) -> dict[str, Any] | None:
    row = session.execute(
        text(
            """
            SELECT id, memory_id, project_id, version, authority_state,
                   origin_type, origin_actor_type, origin_actor_id,
                   actor_type, actor_id, source_ref, evidence_ref, evidence_status,
                   result_ref, run_id, provider, model, runtime, contract_id,
                   promotion_gate, promotion_reason, supersedes_memory_id,
                   superseded_by_memory_id, previous_event_id, operation_key, created_at
            FROM memory_authority_events
            WHERE operation_key = :operation_key
            """
        ),
        {"operation_key": operation_key},
    ).mappings().first()
    return dict(row) if row is not None else None


def insert_authority_event(
    session: Session,
    *,
    memory_id: str,
    project_id: str,
    version: int,
    authority_state: str,
    origin_type: str,
    origin_actor_type: str | None,
    origin_actor_id: str | None,
    actor_type: str | None,
    actor_id: str | None,
    source_ref: str | None,
    evidence_ref: str | None,
    evidence_status: str,
    result_ref: str | None,
    run_id: str | None,
    provider: str | None,
    model: str | None,
    runtime: str | None,
    contract_id: str | None,
    promotion_gate: str | None,
    promotion_reason: str | None,
    supersedes_memory_id: str | None,
    superseded_by_memory_id: str | None,
    previous_event_id: str | None,
    operation_key: str,
) -> dict[str, Any]:
    row = session.execute(
        text(
            """
            INSERT INTO memory_authority_events
              (memory_id, project_id, version, authority_state, origin_type,
               origin_actor_type, origin_actor_id, actor_type, actor_id,
               source_ref, evidence_ref, evidence_status, result_ref, run_id,
               provider, model, runtime, contract_id, promotion_gate,
               promotion_reason, supersedes_memory_id, superseded_by_memory_id,
               previous_event_id, operation_key)
            VALUES
              (CAST(:memory_id AS uuid), CAST(:project_id AS uuid), :version,
               :authority_state, :origin_type, :origin_actor_type, :origin_actor_id,
               :actor_type, :actor_id, :source_ref, :evidence_ref, :evidence_status,
               :result_ref, CAST(:run_id AS uuid), :provider, :model, :runtime,
               :contract_id, :promotion_gate, :promotion_reason,
               CAST(:supersedes_memory_id AS uuid),
               CAST(:superseded_by_memory_id AS uuid),
               CAST(:previous_event_id AS uuid), :operation_key)
            RETURNING id, memory_id, project_id, version, authority_state,
                      origin_type, origin_actor_type, origin_actor_id,
                      actor_type, actor_id, source_ref, evidence_ref, evidence_status,
                      result_ref, run_id, provider, model, runtime, contract_id,
                      promotion_gate, promotion_reason, supersedes_memory_id,
                      superseded_by_memory_id, previous_event_id, operation_key, created_at
            """
        ),
        {
            "memory_id": memory_id,
            "project_id": project_id,
            "version": version,
            "authority_state": authority_state,
            "origin_type": origin_type,
            "origin_actor_type": origin_actor_type,
            "origin_actor_id": origin_actor_id,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "source_ref": source_ref,
            "evidence_ref": evidence_ref,
            "evidence_status": evidence_status,
            "result_ref": result_ref,
            "run_id": run_id,
            "provider": provider,
            "model": model,
            "runtime": runtime,
            "contract_id": contract_id,
            "promotion_gate": promotion_gate,
            "promotion_reason": promotion_reason,
            "supersedes_memory_id": supersedes_memory_id,
            "superseded_by_memory_id": superseded_by_memory_id,
            "previous_event_id": previous_event_id,
            "operation_key": operation_key,
        },
    ).mappings().one()
    return dict(row)


def update_memory_compatibility(
    session: Session,
    *,
    memory_id: str,
    source_trust_level: str | None = None,
    verification_status: str | None = None,
    freshness_status: str | None = None,
) -> None:
    session.execute(
        text(
            """
            UPDATE memory_records
            SET source_trust_level = COALESCE(:source_trust_level, source_trust_level),
                verification_status = COALESCE(:verification_status, verification_status),
                freshness_status = COALESCE(:freshness_status, freshness_status),
                updated_at = now()
            WHERE id = CAST(:memory_id AS uuid)
            """
        ),
        {
            "memory_id": memory_id,
            "source_trust_level": source_trust_level,
            "verification_status": verification_status,
            "freshness_status": freshness_status,
        },
    )


def update_memory_status(
    session: Session,
    *,
    memory_id: str,
    verification_status: str | None = None,
    freshness_status: str | None = None,
    expected_authority_version: int | None = None,
) -> None:
    if verification_status is not None:
        if expected_authority_version is None:
            raise ValueError("expected_authority_version is required for authority status changes")
        current = get_current_authority(session, memory_id=memory_id, lock=True)
        if current is None or int(current["version"]) != expected_authority_version:
            raise ValueError("STALE_MEMORY_VERSION")
    session.execute(
        text(
            """
            UPDATE memory_records
            SET verification_status = COALESCE(:verification_status, verification_status),
                freshness_status = COALESCE(:freshness_status, freshness_status),
                updated_at = now()
            WHERE id = CAST(:memory_id AS uuid)
            """
        ),
        {
            "memory_id": memory_id,
            "verification_status": verification_status,
            "freshness_status": freshness_status,
        },
    )


def insert_relationship(
    session: Session,
    *,
    project_id: str,
    from_memory_id: str,
    to_memory_id: str,
    relationship_type: str,
    evidence_uri: str | None = None,
) -> None:
    session.execute(
        text(
            """
            INSERT INTO memory_relationships
              (project_id, from_memory_id, to_memory_id, relationship_type, evidence_uri)
            VALUES
              (CAST(:project_id AS uuid), CAST(:from_memory_id AS uuid), CAST(:to_memory_id AS uuid),
               :relationship_type, :evidence_uri)
            ON CONFLICT (from_memory_id, to_memory_id, relationship_type) DO NOTHING
            """
        ),
        {
            "project_id": project_id,
            "from_memory_id": from_memory_id,
            "to_memory_id": to_memory_id,
            "relationship_type": relationship_type,
            "evidence_uri": evidence_uri,
        },
    )


def create_run(
    session: Session,
    *,
    project_id: str,
    run_type: str,
    worker_type: str,
    status: str = "CREATED",
) -> str:
    run_id = session.execute(
        text(
            """
            INSERT INTO context_runs (project_id, run_type, worker_type, status)
            VALUES (CAST(:project_id AS uuid), :run_type, :worker_type, :status)
            RETURNING id
            """
        ),
        {"project_id": project_id, "run_type": run_type, "worker_type": worker_type, "status": status},
    ).scalar_one()
    return str(run_id)


def append_event(
    session: Session,
    *,
    run_id: str,
    project_id: str,
    event_type: str,
    payload_json: dict[str, Any],
    evidence_uri: str | None = None,
) -> str:
    session.execute(
        text("SELECT id FROM context_runs WHERE id = CAST(:run_id AS uuid) FOR UPDATE"),
        {"run_id": run_id},
    ).scalar_one()
    sequence_number = session.execute(
        text(
            """
            SELECT COALESCE(MAX(sequence_number), 0) + 1
            FROM run_events
            WHERE run_id = CAST(:run_id AS uuid)
            """
        ),
        {"run_id": run_id},
    ).scalar_one()
    event_id = session.execute(
        text(
            """
            INSERT INTO run_events
              (run_id, project_id, event_type, sequence_number, payload_json, evidence_uri)
            VALUES
              (CAST(:run_id AS uuid), CAST(:project_id AS uuid), :event_type, :sequence_number,
               CAST(:payload_json AS jsonb), :evidence_uri)
            RETURNING id
            """
        ),
        {
            "run_id": run_id,
            "project_id": project_id,
            "event_type": event_type,
            "sequence_number": sequence_number,
            "payload_json": _json(payload_json),
            "evidence_uri": evidence_uri,
        },
    ).scalar_one()
    return str(event_id)


def lock_decision(session: Session, decision_id: str) -> dict[str, Any] | None:
    """One ledger entry, locked so that two answers cannot pass each other, and whether a later one supersedes it."""
    row = session.execute(text(
        "SELECT project_id::text AS project_id, run_id::text AS run_id, decision_type, question, decision, status, "
        "evidence_uri FROM memory_decisions WHERE id = CAST(:id AS uuid) FOR UPDATE"), {"id": decision_id}).mappings().first()
    if row is None:
        return None
    answered = session.execute(text(
        "SELECT EXISTS (SELECT 1 FROM memory_decisions WHERE supersedes_decision_id = CAST(:id AS uuid))"),
        {"id": decision_id}).scalar_one()
    return {**row, "answered": bool(answered)}


def insert_decision(
    session: Session,
    *,
    project_id: str,
    run_id: str | None,
    decision_type: str,
    question: str,
    decision: str,
    rationale: str,
    status: str,
    decided_by: str | None,
    evidence_uri: str | None,
    supersedes_decision_id: str | None = None,
) -> str:
    decision_id = session.execute(
        text(
            """
            INSERT INTO memory_decisions
              (project_id, run_id, decision_type, question, decision, rationale, status,
               decided_by, evidence_uri, decided_at, supersedes_decision_id)
            VALUES
              (CAST(:project_id AS uuid), CAST(:run_id AS uuid), :decision_type, :question,
               :decision, :rationale, :status, :decided_by, :evidence_uri,
               CASE WHEN :status IN ('APPROVED', 'REJECTED') THEN now() ELSE NULL END,
               CAST(:supersedes_decision_id AS uuid))
            RETURNING id
            """
        ),
        {
            "project_id": project_id,
            "run_id": run_id,
            "decision_type": decision_type,
            "question": question,
            "decision": decision,
            "rationale": rationale,
            "status": status,
            "decided_by": decided_by,
            "evidence_uri": evidence_uri,
            "supersedes_decision_id": supersedes_decision_id,
        },
    ).scalar_one()
    return str(decision_id)


def insert_artifact(
    session: Session,
    *,
    project_id: str,
    run_id: str | None,
    artifact_type: str,
    canonical_path: str,
    sha256: str,
    size_bytes: int,
    media_type: str,
    verification_status: str,
) -> str:
    artifact_id = session.execute(
        text(
            """
            INSERT INTO memory_artifacts
              (project_id, run_id, artifact_type, canonical_path, sha256, size_bytes,
               media_type, verification_status)
            VALUES
              (CAST(:project_id AS uuid), CAST(:run_id AS uuid), :artifact_type,
               :canonical_path, :sha256, :size_bytes, :media_type, :verification_status)
            RETURNING id
            """
        ),
        {
            "project_id": project_id,
            "run_id": run_id,
            "artifact_type": artifact_type,
            "canonical_path": canonical_path,
            "sha256": sha256,
            "size_bytes": size_bytes,
            "media_type": media_type,
            "verification_status": verification_status,
        },
    ).scalar_one()
    return str(artifact_id)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_hash_for_text(text_value: str) -> str:
    return sha256_bytes(text_value.encode("utf-8"))
