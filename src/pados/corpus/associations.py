# SPDX-License-Identifier: AGPL-3.0-only
"""The project side of a canonical document: which project holds it, and which versions that project imported.

Canonical rows (``corpus_documents``, versions, pages, chunks, evidence) belong to no project. Every read goes through
``corpus_project_document_versions``: a version another project added to the same canonical document is not visible,
and nothing here ever tells a caller that somebody else already held the bytes.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.enterprise.classification import DataClassification


@dataclass(frozen=True)
class Provenance:
    """What the importing project itself said about its file. Never taken from another project's import."""

    file_name: str
    title: str
    actor: str
    classification: DataClassification
    malware_scan: str = "NOT_CONFIGURED"
    parser_version: str = "pypdf"
    warnings: tuple[str, ...] = ()


def _lock(session: Session, name: str) -> None:
    key = int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big", signed=True)
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def lock_content(session: Session, content_hash: str) -> None:
    """Serialize import and purge of the same bytes until the transaction ends."""
    _lock(session, f"corpus:{content_hash}")


def lock_project(session: Session, project_id: UUID, purpose: str) -> None:
    """Serialize one kind of decision within a project. Always taken after the content locks."""
    _lock(session, f"corpus-project:{purpose}:{project_id}")


def lock_staging(session: Session) -> None:
    """Serialize what all projects share: the room for waiting uploads. Always the last lock of a transaction."""
    _lock(session, "corpus-staging")


def project_classification(session: Session, project_id: UUID) -> DataClassification:
    """The project's own level; an unknown or missing value is the strictest one."""
    value = session.execute(text("SELECT classification FROM projects WHERE id = :p"), {"p": project_id}).scalar()
    try:
        return DataClassification(str(value or "").strip().upper())
    except ValueError:
        return DataClassification.RESTRICTED


def association_holding(session: Session, project_id: UUID, content_hash: str) -> UUID | None:
    """The project's own document that already holds these bytes, if any."""
    row = session.execute(text(
        "SELECT m.project_document_id FROM corpus_project_document_versions m "
        "JOIN corpus_document_versions v ON v.id = m.document_version_id "
        "WHERE m.project_id = :p AND left(v.content_hash, 64) = :h LIMIT 1"), {"p": project_id, "h": content_hash}).scalar()
    return UUID(str(row)) if row else None


def associate(session: Session, project_id: UUID, document_id: UUID, provenance: Provenance) -> UUID:
    """The project's association with ``document_id``, created when missing (an existing one is left as it is)."""
    session.execute(text(
        "INSERT INTO corpus_project_documents(id, project_id, document_id, title, classification, created_by, "
        "updated_by) VALUES (:i, :p, :d, :t, :c, :a, :a) ON CONFLICT (project_id, document_id) DO NOTHING"),
        {"i": uuid4(), "p": project_id, "d": document_id, "t": provenance.title[:500] or provenance.file_name,
         "c": provenance.classification.value, "a": provenance.actor})
    return UUID(str(session.execute(text(
        "SELECT id FROM corpus_project_documents WHERE project_id = :p AND document_id = :d"),
        {"p": project_id, "d": document_id}).scalar_one()))


def add_version(session: Session, project_id: UUID, association_id: UUID, version_id: UUID,
                provenance: Provenance) -> int:
    """Record that the project imported ``version_id`` as its next version of this document."""
    session.execute(text("SELECT 1 FROM corpus_project_documents WHERE id = :a FOR UPDATE"), {"a": association_id})
    ordinal = int(session.execute(text(
        "INSERT INTO corpus_project_document_versions(id, project_document_id, project_id, document_version_id, "
        "ordinal, file_name, malware_scan, parser_version, warnings, imported_by) SELECT :i, :a, :p, :v, "
        "coalesce(max(ordinal), 0) + 1, :f, :s, :r, CAST(:w AS jsonb), :by FROM corpus_project_document_versions WHERE project_document_id = :a RETURNING ordinal"),
        {"i": uuid4(), "a": association_id, "p": project_id, "v": version_id, "f": provenance.file_name,
         "s": provenance.malware_scan, "r": provenance.parser_version, "w": json.dumps(list(provenance.warnings)),
         "by": provenance.actor}).scalar_one())
    session.execute(text("UPDATE corpus_project_documents SET updated_at = now(), updated_by = :by WHERE id = :a"),
                    {"a": association_id, "by": provenance.actor})
    return ordinal


def new_canonical_document(session: Session, title: str, *, authors: Sequence[str] = ()) -> UUID:
    """A canonical row. ``project_id`` stays empty: since 20261223_0021 only associations name a project."""
    document_id = uuid4()
    session.execute(text("INSERT INTO corpus_documents(id, canonical_title, authors, status, document_type) "
                         "VALUES (:i, :t, CAST(:a AS jsonb), 'PUBLISHED', 'DOCUMENT')"),
                    {"i": document_id, "t": title[:500], "a": json.dumps(list(authors)[:50])})
    return document_id


def canonical_for(session: Session, project_id: UUID, version_id: UUID, title: str) -> UUID:
    """The canonical document a project's new association points at when it imports an existing version.

    Normally the version's own document. When the project already has an association with it (it imported another
    version of the same canonical document as a separate file), a fresh canonical row keeps the two apart. The lock makes
    two such imports at the same moment see each other: otherwise the second file would silently become a version of
    the first and take over its level.
    """
    lock_project(session, project_id, "associate")
    document_id = UUID(str(session.execute(text(
        "SELECT document_id FROM corpus_document_versions WHERE id = :v"), {"v": version_id}).scalar_one()))
    taken = session.execute(text(
        "SELECT 1 FROM corpus_project_documents WHERE project_id = :p AND document_id = :d"),
        {"p": project_id, "d": document_id}).scalar()
    return new_canonical_document(session, title) if taken else document_id
