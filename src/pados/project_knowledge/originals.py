# SPDX-License-Identifier: AGPL-3.0-only
"""The original files of a project, kept only when a person turned this on for the project.

The bytes are in the corpus database, once for each content, next to the text they belong to. So one transaction stores
or removes both, a backup and a restore bring both, and there is no folder that could disagree with the database. A project
sees and counts only its own references; the bytes are deleted with the last one, whoever held it, and nobody is told.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.corpus.associations import lock_content, lock_project
from pados.project_knowledge.documents import base_name, iso
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.formats import MIB, format_of

DEFAULT_LIMIT = 2048 * MIB  # of one project, when the storage policy names no budget for it
NOT_KEPT_BUDGET = "ORIGINAL_NOT_KEPT_BUDGET"


def wanted(session: Session, project: UUID) -> bool:
    return bool(session.execute(text("SELECT keep_originals FROM corpus_project_knowledge_settings WHERE project_id = :p"),
                                {"p": project}).scalar())


def choose(session: Session, project: UUID, keep: bool, *, actor: str) -> None:
    session.execute(text(
        "INSERT INTO corpus_project_knowledge_settings(project_id, keep_originals, updated_by) VALUES (:p, :k, :a) "
        "ON CONFLICT (project_id) DO UPDATE SET keep_originals = :k, updated_by = :a, updated_at = now()"),
        {"p": project, "k": keep, "a": actor})


def usage(session: Session, projects: Sequence[UUID] | None = None) -> dict[UUID, tuple[int, int]]:
    """project -> (files, bytes) as each project counts them, whether or not another project keeps the same content.
    Two versions with the same bytes (the second one read by a newer parser) are one file."""
    rows = session.execute(text(
        "SELECT r.project_id, count(*), sum(o.size_bytes) FROM (SELECT DISTINCT project_id, content_hash "
        "FROM corpus_project_originals WHERE CAST(:p AS uuid[]) IS NULL OR project_id = ANY(CAST(:p AS uuid[]))) r "
        "JOIN corpus_originals o USING (content_hash) GROUP BY 1"),
        {"p": None if projects is None else list(projects)})
    return {UUID(str(row[0])): (int(row[1]), int(row[2])) for row in rows}


def state(session: Session, project: UUID, limit: int) -> dict[str, Any]:
    row = session.execute(text("SELECT keep_originals, updated_by, updated_at FROM corpus_project_knowledge_settings "
                               "WHERE project_id = :p"), {"p": project}).first()
    files, size = usage(session, [project]).get(project, (0, 0))
    return {"keep": bool(row and row[0]), "files": files, "bytes": size, "limit_bytes": limit,
            "changed_by": row[1] if row else None, "changed_at": iso(row[2]) if row else None}


def _version(session: Session, project: UUID, document: UUID, ordinal: int) -> Any:
    row = session.execute(text(
        "SELECT m.id, m.file_name, left(v.content_hash, 64) AS digest FROM corpus_project_document_versions m "
        "JOIN corpus_document_versions v ON v.id = m.document_version_id WHERE m.project_id = :p "
        "AND m.project_document_id = :d AND m.ordinal = :o"),
        {"p": project, "d": document, "o": ordinal}).mappings().first()
    if row is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    return row


def keep(session: Session, project: UUID, document: UUID, content_hash: str, data: bytes, *, actor: str,
         limit: int) -> str | None:
    """Keep the file of the newest version with these bytes, which is not always the newest version of the document (the
    content lock is held). Returns a warning when there is no room."""
    if not wanted(session, project):
        return None
    lock_project(session, project, "originals")  # so that two imports cannot use the same room
    held = session.execute(text("SELECT 1 FROM corpus_project_originals WHERE project_id = :p AND content_hash = :h LIMIT 1"),
                           {"p": project, "h": content_hash}).first()
    if held is None and usage(session, [project]).get(project, (0, 0))[1] + len(data) > limit:
        return NOT_KEPT_BUDGET
    session.execute(text("INSERT INTO corpus_originals(content_hash, size_bytes, content) VALUES (:h, :z, :c) "
                         "ON CONFLICT (content_hash) DO NOTHING"), {"h": content_hash, "z": len(data), "c": data})
    session.execute(text(
        "INSERT INTO corpus_project_originals(version_id, project_id, content_hash, kept_by) "
        "SELECT m.id, :p, :h, :a FROM corpus_project_document_versions m JOIN corpus_document_versions v "
        "ON v.id = m.document_version_id WHERE m.project_id = :p AND m.project_document_id = :d "
        "AND left(v.content_hash, 64) = :h ORDER BY m.ordinal DESC LIMIT 1 ON CONFLICT (version_id) DO NOTHING"),
        {"p": project, "d": document, "h": content_hash, "a": actor})
    return None


def read(session: Session, project: UUID, document: UUID, ordinal: int) -> tuple[str, str, str, bytes]:
    """(file name, media type, SHA-256, bytes) of a version of this project whose file it kept itself."""
    version = _version(session, project, document, ordinal)
    row = session.execute(text(
        "SELECT o.content FROM corpus_project_originals r JOIN corpus_originals o USING (content_hash) "
        "WHERE r.version_id = :v AND r.project_id = :p"), {"v": version["id"], "p": project}).first()
    if row is None:
        raise KnowledgeError("KNOWLEDGE_ORIGINAL_NOT_KEPT")
    name = base_name(version["file_name"])
    return name, format_of(name).media_type, str(version["digest"]), bytes(row[0])


def release(session: Session, hashes: Sequence[str]) -> None:
    """Delete the bytes nobody refers to any more. The caller holds the content locks."""
    session.execute(text("DELETE FROM corpus_originals o WHERE o.content_hash = ANY(:h) AND NOT EXISTS "
                         "(SELECT 1 FROM corpus_project_originals r WHERE r.content_hash = o.content_hash)"),
                    {"h": list(hashes)})


def delete_all(session: Session, project: UUID) -> dict[str, int]:
    """Forget every kept file of this project. Text, evidence and versions stay."""
    hashes = list(session.execute(text("SELECT DISTINCT content_hash FROM corpus_project_originals WHERE project_id = :p "
                                       "ORDER BY content_hash"), {"p": project}).scalars())
    for content_hash in hashes:  # in one order, like every other holder of several content locks
        lock_content(session, content_hash)
    files, size = usage(session, [project]).get(project, (0, 0))
    session.execute(text("DELETE FROM corpus_project_originals WHERE project_id = :p AND content_hash = ANY(:h)"),
                    {"p": project, "h": hashes})
    release(session, hashes)
    return {"files": files, "bytes": size}
