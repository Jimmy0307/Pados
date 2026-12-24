# SPDX-License-Identifier: AGPL-3.0-only
"""Removing a document from one project, and purging stored content that no project holds any more.

A removal always ends the project's own association. The stored content goes with it only when no association is left,
decided under the content lock an import of the same bytes also takes. The answer never says which of the two
happened: that would reveal another project. The person's original file is never touched; PADOS only had a copy.
A purge writes an append-only tombstone with counts and the content hash, and no title, name, text or project.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.lifecycle.minimization import assert_minimized
from pados.project_knowledge import originals
from pados.project_knowledge.documents import association, iso, lock_document_content
from pados.project_knowledge.errors import KnowledgeError

TOMBSTONE_KEYS = ("content_hash", "versions", "pages", "chunks", "evidence_spans", "reason", "purged_by")
PURGE_REASON = "NO_PROJECT_ASSOCIATION_LEFT"


def _effects(session: Session, project: UUID, document: UUID) -> dict[str, int]:
    row = session.execute(text(
        "WITH mine AS (SELECT document_version_id FROM corpus_project_document_versions "
        "              WHERE project_id = :p AND project_document_id = :d) "
        "SELECT (SELECT count(*) FROM mine) AS versions, "
        "(SELECT count(*) FROM corpus_pages JOIN mine USING (document_version_id)) AS units, "
        "(SELECT count(*) FROM corpus_evidence_spans JOIN mine USING (document_version_id)) AS evidence, "
        "(SELECT count(*) FROM corpus_project_relationships WHERE project_id = :p "
        " AND :d IN (left_document_id, right_document_id)) AS relationships"),
        {"p": project, "d": document}).mappings().one()
    return {key: int(value) for key, value in row.items()}


def preview(session: Session, project: UUID, document: UUID) -> dict[str, Any]:
    row = association(session, project, document)
    effects = _effects(session, project, document)
    state = json.dumps([str(document), iso(row["updated_at"]), effects], sort_keys=True)
    return {"document_id": str(document), "title": row["title_override"] or row["title"], "removes": effects,
            "original_file": "NOT_TOUCHED", "stored_content": "PURGED_WHEN_NO_PROJECT_USES_IT",
            "confirmation": hashlib.sha256(state.encode()).hexdigest()}


def _purge_version(session: Session, version: UUID, content_hash: str, actor: str) -> None:
    counts = session.execute(text(
        "SELECT (SELECT count(*) FROM corpus_pages WHERE document_version_id = :v) AS pages, "
        "(SELECT count(*) FROM corpus_chunks WHERE document_version_id = :v) AS chunks, "
        "(SELECT count(*) FROM corpus_evidence_spans WHERE document_version_id = :v) AS evidence_spans"),
        {"v": version}).mappings().one()
    record = {"content_hash": content_hash, "versions": 1, **counts, "reason": PURGE_REASON, "purged_by": actor}
    assert_minimized(record, allowed_keys=TOMBSTONE_KEYS)
    session.execute(text(
        "INSERT INTO corpus_purge_tombstones(id, content_hash, versions, pages, chunks, evidence_spans, reason, "
        "purged_by) VALUES (:i, :content_hash, :versions, :pages, :chunks, :evidence_spans, :reason, :purged_by)"),
        {"i": uuid4(), **record})
    session.execute(text("DELETE FROM corpus_document_versions WHERE id = :v"), {"v": version})


def purge_unused(session: Session, versions: Sequence[tuple[UUID, str]], canonical: Sequence[UUID], actor: str) -> None:
    """Delete the stored content of versions that no project holds any more. The caller holds their content locks."""
    owners = set(canonical)
    for version, content_hash in versions:
        row = session.execute(text(
            "SELECT document_id FROM corpus_document_versions v WHERE id = :v AND NOT EXISTS (SELECT 1 FROM "
            "corpus_project_document_versions m WHERE m.document_version_id = v.id)"), {"v": version}).first()
        if row is not None:
            owners.add(row[0])
            _purge_version(session, version, content_hash, actor)
    sources = session.execute(text(
        "DELETE FROM corpus_documents d WHERE d.id = ANY(:d) "
        "AND NOT EXISTS (SELECT 1 FROM corpus_project_documents a WHERE a.document_id = d.id) "
        "AND NOT EXISTS (SELECT 1 FROM corpus_document_versions v WHERE v.document_id = d.id) RETURNING d.source_id"),
        {"d": list(owners)}).scalars().all()
    session.execute(text(  # the operator import records a file name there
        "DELETE FROM corpus_sources s WHERE s.id = ANY(:s) "
        "AND NOT EXISTS (SELECT 1 FROM corpus_documents d WHERE d.source_id = s.id)"),
        {"s": [source for source in sources if source]})


def remember_levels(session: Session, project: UUID, memberships: Sequence[UUID]) -> None:
    """The same content may also lie in the project folder: removing it here must not lower its level."""
    session.execute(text(
        "INSERT INTO corpus_project_removed_levels(project_id, content_hash, classification) "
        "SELECT DISTINCT a.project_id, left(v.content_hash, 64), a.classification FROM corpus_project_documents a "
        "JOIN corpus_project_document_versions m ON m.project_document_id = a.id "
        "JOIN corpus_document_versions v ON v.id = m.document_version_id WHERE m.id = ANY(:m) AND a.project_id = :p "
        "ON CONFLICT (project_id, content_hash) DO UPDATE SET classification = excluded.classification, recorded_at = now()"),
        {"m": list(memberships), "p": project})


def remove(session: Session, project: UUID, document: UUID, *, confirmation: str, actor: str) -> dict[str, Any]:
    versions = lock_document_content(session, project, document)
    canonical = association(session, project, document, lock=True)["document_id"]
    seen = preview(session, project, document)
    if confirmation != seen["confirmation"]:
        raise KnowledgeError("KNOWLEDGE_PREVIEW_STALE")
    busy = session.execute(text(
        "SELECT 1 FROM corpus_knowledge_jobs WHERE project_id = :p AND status IN ('QUEUED', 'RUNNING') "
        "AND :d IN (target_document_id, result_document_id)"), {"p": project, "d": document}).first()
    if busy:
        raise KnowledgeError("KNOWLEDGE_DOCUMENT_BUSY")
    remember_levels(session, project, list(session.execute(text(
        "SELECT id FROM corpus_project_document_versions WHERE project_id = :p AND project_document_id = :d"),
        {"p": project, "d": document}).scalars()))
    session.execute(text("DELETE FROM corpus_project_documents WHERE id = :d AND project_id = :p"),
                    {"d": document, "p": project})
    purge_unused(session, versions, [canonical], actor)
    originals.release(session, [content_hash for _, content_hash in versions])
    return {"document_id": str(document), "status": "REMOVED", "removed": seen["removes"]}
