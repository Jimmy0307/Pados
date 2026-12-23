# SPDX-License-Identifier: AGPL-3.0-only
"""Read queries of the operator corpus API, each authorized through the asking project's own association.

A row leaves here only with what the asking project itself recorded (title, file name, import time) and with content it
imported. The canonical title, source path, creation time and origin project are never selected: they can come from
another project. An id of another project and an id that does not exist give the same empty result.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.corpus.project_ids import project_view_id, stored_evidence

_COUNTS = """
SELECT (SELECT count(*) FROM corpus_project_documents WHERE project_id = :p) AS documents,
       (SELECT count(*) FROM corpus_project_document_versions WHERE project_id = :p) AS versions,
       (SELECT count(*) FROM corpus_pages x JOIN mine USING (document_version_id)) AS pages,
       (SELECT count(*) FROM corpus_chunks x JOIN mine USING (document_version_id)) AS chunks,
       (SELECT count(*) FROM corpus_evidence_spans x JOIN mine USING (document_version_id)) AS evidence_spans,
       (SELECT count(*) FROM corpus_ingestion_batches WHERE project_id = :p) AS batches,
       (SELECT count(*) FROM states WHERE status = 'DUPLICATE') AS duplicate,
       (SELECT count(*) FROM states WHERE status LIKE 'QUARANTINED%') AS quarantined,
       (SELECT count(*) FROM states WHERE status IN ('PARSE_FAILED', 'VALIDATION_FAILED', 'UNSUPPORTED')) AS failed,
       (SELECT count(*) FROM corpus_document_versions v JOIN mine ON mine.document_version_id = v.id
        WHERE v.extraction_status = 'OCR_REQUIRED') AS ocr_required
"""
_MINE = """
WITH mine AS (SELECT document_version_id FROM corpus_project_document_versions WHERE project_id = :p),
     states AS (SELECT d.status FROM corpus_project_documents a JOIN corpus_documents d ON d.id = a.document_id
                WHERE a.project_id = :p)
"""
_VERSIONS = """
SELECT m.id, m.ordinal, v.content_hash, v.file_size, v.mime_type, m.parser_version, v.extraction_status, v.page_count,
       m.file_name AS source_path, m.warnings, m.imported_at AS created_at
FROM corpus_project_document_versions m
JOIN corpus_project_documents a ON a.id = m.project_document_id
JOIN corpus_document_versions v ON v.id = m.document_version_id
WHERE m.project_id = :p AND a.id = :d ORDER BY m.ordinal DESC
"""
_DOCUMENTS = """
SELECT a.id, coalesce(a.title_override, a.title) AS canonical_title, d.status, a.classification,
       a.created_at, a.updated_at,
       (SELECT count(*) FROM corpus_pages x JOIN corpus_project_document_versions m USING (document_version_id)
        WHERE m.project_document_id = a.id) AS pages,
       (SELECT count(*) FROM corpus_chunks x JOIN corpus_project_document_versions m USING (document_version_id)
        WHERE m.project_document_id = a.id) AS chunks
FROM corpus_project_documents a JOIN corpus_documents d ON d.id = a.document_id WHERE a.project_id = :p
"""
_EVIDENCE = """
SELECT e.id, a.id AS document_id, m.id AS document_version_id, e.page_id, e.chunk_id, e.section, e.char_start, e.char_end,
       e.quoted_text, e.anchor_label, x.page_number, coalesce(a.title_override, a.title) AS canonical_title,
       m.file_name AS source_path, c.normalized_text
FROM corpus_evidence_spans e
JOIN corpus_project_document_versions m ON m.document_version_id = e.document_version_id
JOIN corpus_project_documents a ON a.id = m.project_document_id
JOIN corpus_pages x ON x.id = e.page_id
LEFT JOIN corpus_chunks c ON c.id = e.chunk_id
WHERE m.project_id = :p
"""


def _all(session: Session, sql: str, **values: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(sql), values).mappings()]


def counts(session: Session, project_id: UUID) -> dict[str, int]:
    return {key: int(value) for key, value in _all(session, _MINE + _COUNTS, p=project_id)[0].items()}


def known_hashes(session: Session, project_id: UUID) -> set[str]:
    return set(session.execute(text(
        "SELECT left(v.content_hash, 64) FROM corpus_project_document_versions m JOIN corpus_document_versions v "
        "ON v.id = m.document_version_id WHERE m.project_id = :p"), {"p": project_id}).scalars())


def documents(session: Session, project_id: UUID, *, limit: int, offset: int) -> list[dict[str, Any]]:
    rows = _all(session, _DOCUMENTS + " ORDER BY a.updated_at DESC, a.id LIMIT :l OFFSET :o",
                p=project_id, l=limit, o=offset)
    return [{**row, "latest_version": next(iter(versions(session, project_id, row["id"])), None)} for row in rows]


def document(session: Session, project_id: UUID, document_id: UUID) -> dict[str, Any] | None:
    return next(iter(_all(session, _DOCUMENTS + " AND a.id = :d", p=project_id, d=document_id)), None)


def versions(session: Session, project_id: UUID, document_id: UUID) -> list[dict[str, Any]]:
    return _all(session, _VERSIONS, p=project_id, d=document_id)


def _as_seen(row: dict[str, Any]) -> dict[str, Any]:
    """The row with this project's own ids instead of the stored ones, which every holder of the bytes shares."""
    membership = row["document_version_id"]
    return {key: project_view_id(membership, value) if key in {"id", "page_id", "chunk_id"} and value else value
            for key, value in row.items() if key != "normalized_text"}


def page(session: Session, project_id: UUID, document_id: UUID,
         number: int) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """The page of the newest version this project imported that has it, and its evidence spans."""
    found = next(iter(_all(session, (
        "SELECT x.id, a.id AS document_id, m.id AS document_version_id, x.page_number, x.section, x.text_content, "
        "x.normalized_text, x.char_start, x.char_end FROM corpus_pages x "
        "JOIN corpus_project_document_versions m ON m.document_version_id = x.document_version_id "
        "JOIN corpus_project_documents a ON a.id = m.project_document_id "
        "WHERE m.project_id = :p AND a.id = :d AND x.page_number = :n ORDER BY m.ordinal DESC LIMIT 1"),
        p=project_id, d=document_id, n=number)), None)
    if found is None:
        return None
    spans = _all(session, _EVIDENCE + " AND e.page_id = :x ORDER BY e.char_start", p=project_id, x=found["id"])
    return {**_as_seen(found), "normalized_text": found["normalized_text"]}, [_as_seen(row) for row in spans]


def evidence(session: Session, project_id: UUID, evidence_id: UUID) -> dict[str, Any] | None:
    stored = stored_evidence(session, project_id, evidence_id)
    row = next(iter(_all(session, _EVIDENCE + " AND e.id = :e", p=project_id, e=stored)), None)
    return None if row is None else _as_seen(row)


def keyword_search(session: Session, project_id: UUID, needle: str, *, limit: int) -> list[dict[str, Any]]:
    escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = _all(session, _EVIDENCE + (
        " AND c.embedding_status = 'PUBLISHED' AND (c.normalized_text ILIKE :q OR e.quoted_text ILIKE :q) "
        "ORDER BY a.id, m.ordinal, x.page_number, c.chunk_order, e.char_start LIMIT :l"),
        p=project_id, q=f"%{escaped}%", l=limit)
    return [{**_as_seen(row), "normalized_text": row["normalized_text"]} for row in rows]
