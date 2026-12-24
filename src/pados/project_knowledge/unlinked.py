# SPDX-License-Identifier: AGPL-3.0-only
"""Documents that lie in the corpus database but belong to no project, and giving one of them to a project.

The import of the older operator page writes project documents, so its files are found by search and chat like any other.
What can be left are documents of early installations that were stored without a project. No project shows them, because
nobody said who may read them. A person says it here, one document at a time: which project, and which level. A document
that was once recorded for another project is not handed over. Its stored text, evidence and creation stay as they are.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.corpus.associations import Provenance, add_version, associate, association_holding, lock_content
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.documents import base_name, iso
from pados.project_knowledge.errors import KnowledgeError

MAX_LISTED = 200
_WITHOUT = ("NOT EXISTS (SELECT 1 FROM corpus_project_documents a WHERE a.document_id = d.id) "
            "AND EXISTS (SELECT 1 FROM corpus_document_versions v JOIN corpus_chunks c ON c.document_version_id = v.id "
            "WHERE v.document_id = d.id)")


def list_unlinked(session: Session) -> dict[str, Any]:
    rows = session.execute(text(
        "SELECT d.id, d.canonical_title, d.created_at, d.project_id, count(v.id) AS versions, sum(v.page_count) AS pages, "
        "(array_agg(v.source_path ORDER BY v.created_at DESC))[1] AS file_name, count(*) OVER () AS total "
        f"FROM corpus_documents d JOIN corpus_document_versions v ON v.document_id = d.id WHERE {_WITHOUT} "
        "GROUP BY d.id ORDER BY d.created_at DESC, d.id LIMIT :n"), {"n": MAX_LISTED}).mappings().all()
    return {"total": int(rows[0]["total"]) if rows else 0, "documents": [
        {"id": str(row["id"]), "title": row["canonical_title"], "file_name": base_name(str(row["file_name"] or "")),
         "versions": int(row["versions"]), "pages": int(row["pages"] or 0), "stored_at": iso(row["created_at"]),
         "recorded_project_id": str(row["project_id"]) if row["project_id"] else None} for row in rows]}


def _versions(session: Session, document: UUID) -> list[Any]:
    return list(session.execute(text(
        "SELECT id, left(content_hash, 64) AS digest, source_path, parser_version, warnings FROM corpus_document_versions "
        "WHERE document_id = :d ORDER BY created_at, id"), {"d": document}).mappings())


def link(session: Session, project: UUID, document: UUID, level: DataClassification, *, floor: DataClassification,
         actor: str) -> UUID:
    if level.rank < floor.rank:
        raise KnowledgeError("KNOWLEDGE_CLASSIFICATION_BELOW_PROJECT")
    for digest in sorted({str(item["digest"]) for item in _versions(session, document)}):
        lock_content(session, digest)
    row = session.execute(text(f"SELECT d.canonical_title, d.project_id FROM corpus_documents d WHERE d.id = :d AND {_WITHOUT} "
                               "FOR UPDATE OF d"), {"d": document}).first()
    if row is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    if row[1] is not None and UUID(str(row[1])) != project:
        raise KnowledgeError("KNOWLEDGE_BELONGS_TO_OTHER_PROJECT")
    versions = _versions(session, document)
    for item in versions:
        if held := association_holding(session, project, str(item["digest"])):
            raise KnowledgeError("KNOWLEDGE_ALREADY_IN_PROJECT", document_id=str(held))
    linked: UUID | None = None
    for item in versions:
        name = base_name(str(item["source_path"] or "")) or "document.pdf"
        provenance = Provenance(name, str(row[0] or name), actor, level, parser_version=str(item["parser_version"]),
                                warnings=tuple(str(warning) for warning in item["warnings"] or ()))
        linked = linked or associate(session, project, document, provenance)
        add_version(session, project, linked, UUID(str(item["id"])), provenance)
    if linked is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    return linked
