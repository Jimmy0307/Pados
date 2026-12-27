# SPDX-License-Identifier: AGPL-3.0-only
"""Import and reindex jobs: one durable row each, with stage, progress, error code and attempts.

The row is the truth and the thread is not: a job whose process went away is reported as interrupted and can be tried
again. Every write of a running job names the RUNNING state, so a job that was declared interrupted cannot finish later.
"""
from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.corpus.associations import lock_project, lock_staging
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.documents import iso
from pados.project_knowledge.errors import CODES, KnowledgeError

MAX_OPEN_JOBS = 20
STALE_SECONDS = 180  # several heartbeats of the process that owns the job (``service.HEARTBEAT_SECONDS``)
# Copies kept for waiting, running and retryable imports of the whole installation. A person frees room with "cancel".
MAX_STAGED_BYTES = 1024 * 1024 * 1024


@dataclass(frozen=True)
class NewJob:
    kind: str
    actor: str
    file_name: str | None = None
    file_size: int | None = None
    content_hash: str | None = None
    title: str | None = None
    classification: DataClassification | None = None
    target: UUID | None = None
    folder: str | None = None  # of a file that came from a chosen folder (``folders``), with its path there
    path: str | None = None


def view(row: Any) -> dict[str, Any]:
    code = row["error_code"]
    document = row["result_document_id"] or row["target_document_id"]
    return {"id": str(row["id"]), "kind": row["kind"], "status": row["status"], "stage": row["stage"],
            "progress": {"done": row["progress_done"], "total": row["progress_total"]}, "file_name": row["file_name"],
            "size_bytes": row["file_size"], "document_id": str(document) if document else None,
            "outcome": row["outcome"], "source_path": row["source_path"], "warnings": list(row["warnings"]), "error_code": code,
            "retryable": bool(row["retryable"]) and row["status"] == "FAILED", "attempts": row["attempts"],
            "created_by": row["created_by"], "created_at": iso(row["created_at"]),
            "finished_at": iso(row["finished_at"])}


def assert_capacity(session: Session, project: UUID) -> None:
    waiting = session.execute(text("SELECT count(*) FROM corpus_knowledge_jobs WHERE project_id = :p "
                                   "AND status IN ('QUEUED', 'RUNNING')"), {"p": project}).scalar_one()
    if waiting >= MAX_OPEN_JOBS:
        raise KnowledgeError("KNOWLEDGE_QUEUE_FULL")


def assert_staging_room(session: Session, size: int = 0) -> None:
    kept = session.execute(text(
        "SELECT coalesce(sum(file_size), 0) FROM corpus_knowledge_jobs WHERE kind = 'IMPORT' "
        "AND (status IN ('QUEUED', 'RUNNING') OR (status = 'FAILED' AND retryable))")).scalar_one()
    if kept + size >= MAX_STAGED_BYTES:
        raise KnowledgeError("KNOWLEDGE_STAGING_FULL")


def insert(session: Session, project: UUID, job: NewJob, *, identity: UUID | None = None) -> UUID:
    lock_project(session, project, "jobs")  # so that uploads ending together cannot pass the limit together
    assert_capacity(session, project)
    if job.kind == "IMPORT":
        lock_staging(session)  # the room is shared by all projects
        assert_staging_room(session, job.file_size or 0)
    identity = identity or uuid4()
    session.execute(text(
        "INSERT INTO corpus_knowledge_jobs(id, project_id, kind, status, stage, file_name, file_size, content_hash, "
        "title, classification, target_document_id, source_folder, source_path, created_by, heartbeat_at) VALUES (:i, :p, :k, 'QUEUED', 'QUEUED', "
        ":f, :z, :h, :t, :c, :d, :sf, :sp, :a, now())"),
        {"i": identity, "p": project, "k": job.kind, "f": job.file_name, "z": job.file_size, "h": job.content_hash,
         "t": job.title, "c": job.classification.value if job.classification else None, "d": job.target,
         "sf": job.folder, "sp": job.path, "a": job.actor})
    return identity


def recorded(session: Session, identity: UUID) -> bool:
    """Whether any project has this job, in any state."""
    return session.execute(text("SELECT 1 FROM corpus_knowledge_jobs WHERE id = :i"), {"i": identity}).first() is not None


def get(session: Session, project: UUID, identity: UUID) -> Any:
    row = session.execute(text("SELECT * FROM corpus_knowledge_jobs WHERE id = :i AND project_id = :p"),
                          {"i": identity, "p": project}).mappings().first()
    if row is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    return row


def recent(session: Session, project: UUID, *, limit: int = 50) -> list[dict[str, Any]]:
    rows = session.execute(text("SELECT * FROM corpus_knowledge_jobs WHERE project_id = :p "
                                "ORDER BY created_at DESC, id LIMIT :l"), {"p": project, "l": limit}).mappings()
    return [view(row) for row in rows]


def mark_interrupted(session: Session, project: UUID, active: Collection[UUID]) -> None:
    """Open jobs that are not of this process and whose process no longer refreshes them (``beat``): it ended."""
    session.execute(text(
        "UPDATE corpus_knowledge_jobs SET status = 'FAILED', error_code = 'KNOWLEDGE_INTERRUPTED', retryable = true, "
        "finished_at = now() WHERE project_id = :p AND status IN ('QUEUED', 'RUNNING') AND NOT id = ANY(:a) "
        "AND heartbeat_at < now() - make_interval(secs => :s)"),
        {"p": project, "a": list(active), "s": STALE_SECONDS})


def beat(session: Session, owned: Collection[UUID]) -> None:
    """The process that will run or runs these jobs is alive. A row that is being written just now needs no beat."""
    session.execute(text(
        "UPDATE corpus_knowledge_jobs SET heartbeat_at = now() WHERE id IN (SELECT id FROM corpus_knowledge_jobs "
        "WHERE id = ANY(:o) AND status IN ('QUEUED', 'RUNNING') ORDER BY id FOR UPDATE SKIP LOCKED)"), {"o": list(owned)})


def _advance(session: Session, identity: UUID, assignment: str, state: str, **values: Any) -> bool:
    return session.execute(text(
        f"UPDATE corpus_knowledge_jobs SET {assignment}, heartbeat_at = now() WHERE id = :i AND status = :was "
        "RETURNING id"), {"i": identity, "was": state, **values}).scalar() is not None


def start(session: Session, identity: UUID) -> bool:
    return _advance(session, identity, "status = 'RUNNING', attempts = attempts + 1, error_code = NULL, "
                                       "retryable = false", "QUEUED")


def report(session: Session, identity: UUID, stage: str, done: int = 0, total: int = 0) -> None:
    if not _advance(session, identity, "stage = :g, progress_done = :n, progress_total = :m", "RUNNING",
                    g=stage, n=done, m=total):
        raise KnowledgeError("KNOWLEDGE_INTERRUPTED")


def published(session: Session, identity: UUID, document: UUID, *, existed: bool, outcome: str, warnings: list[str]) -> None:
    """Runs in the transaction that stores the document: both are visible, or neither is. ``existed``: the document was
    there before, which for a file of a folder is known only now. A later attempt that only embeds ends with this outcome."""
    if not _advance(session, identity, "result_document_id = :d, target_document_id = :t, stage = 'STORED', outcome = :o, "
                                       "warnings = CAST(:w AS jsonb)", "RUNNING",
                    d=document, t=document if existed else None, o=outcome, w=json.dumps(warnings)):
        raise KnowledgeError("KNOWLEDGE_INTERRUPTED")


def succeed(session: Session, identity: UUID, outcome: str, warnings: list[str]) -> None:
    _advance(session, identity, "status = 'SUCCEEDED', stage = 'DONE', outcome = :o, warnings = CAST(:w AS jsonb), "
                                "finished_at = now()", "RUNNING", o=outcome, w=json.dumps(warnings))


def fail(session: Session, identity: UUID, error: KnowledgeError) -> bool:
    """Whether the job was still running."""
    document = UUID(error.document_id) if error.document_id else None
    return _advance(session, identity, "status = 'FAILED', error_code = :c, retryable = :r, finished_at = now(), "
                                "result_document_id = coalesce(CAST(:d AS uuid), result_document_id)", "RUNNING",
             c=error.code, r=CODES[error.code][1], d=document)


def requeue(session: Session, project: UUID, identity: UUID) -> None:
    assert_capacity(session, project)
    row = get(session, project, identity)
    if not row["retryable"] or not _advance(
            session, identity, "status = 'QUEUED', stage = 'QUEUED', finished_at = NULL, progress_done = 0, "
                               "progress_total = 0", "FAILED"):
        raise KnowledgeError("KNOWLEDGE_JOB_NOT_RETRYABLE")


def cancel(session: Session, project: UUID, identity: UUID) -> None:
    """A waiting, running or failed job. The thread of a running one sees it at its next ``report``, before each page of a scan, and
    can store no document any more (``published``). A document that is stored already stays."""
    get(session, project, identity)
    if session.execute(text(
            "UPDATE corpus_knowledge_jobs SET status = 'CANCELLED', retryable = false, finished_at = now() WHERE id = :i "
            "AND status IN ('QUEUED', 'RUNNING', 'FAILED') RETURNING id"), {"i": identity}).scalar() is None:
        raise KnowledgeError("KNOWLEDGE_JOB_NOT_CANCELLABLE")
