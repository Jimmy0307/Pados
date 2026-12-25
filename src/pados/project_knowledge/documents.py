# SPDX-License-Identifier: AGPL-3.0-only
"""Documents of one project: list, detail, units, evidence and project metadata.

Every statement starts from ``corpus_project_documents`` / ``corpus_project_document_versions`` with the asking
project's id. Ids handed out are the project's own (association and membership ids), never canonical ones, and an id
of another project answers ``KNOWLEDGE_NOT_FOUND`` exactly like an id that does not exist.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.corpus.associations import lock_content
from pados.corpus.project_ids import project_view_id, stored_evidence
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.formats import format_label
from pados.project_knowledge.page_notes import about_pages
from pados.project_knowledge.units import anchor_label

MAX_TAGS, MAX_TAG_CHARS, MAX_NOTES, MAX_TITLE = 20, 60, 10_000, 500
_VERSION = """
SELECT m.id, m.ordinal, m.file_name, m.malware_scan, m.imported_by, m.imported_at, m.project_document_id,
       m.parser_version, m.warnings, v.file_size, v.content_hash,
       EXISTS (SELECT 1 FROM corpus_project_originals o WHERE o.version_id = m.id) AS original_kept,
       (SELECT count(*) FROM corpus_pages x WHERE x.document_version_id = v.id) AS units,
       (SELECT count(*) FROM corpus_chunks c WHERE c.document_version_id = v.id) AS chunks,
       CASE WHEN m.embedded_model = :model THEN m.embedded_chunks ELSE 0 END AS embedded
FROM corpus_project_document_versions m JOIN corpus_document_versions v ON v.id = m.document_version_id
WHERE m.project_id = :p AND m.project_document_id = ANY(:d) ORDER BY m.ordinal DESC
"""


def uuid_or_missing(value: str) -> UUID:
    """A malformed id is simply an id that does not exist."""
    try:
        return UUID(value)
    except ValueError:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND") from None


def iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def base_name(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).name


def _digest(stored: str) -> str | None:
    """Rows of a failed operator import carry a placeholder instead of a digest."""
    return stored[:64] if re.fullmatch(r"[0-9a-f]{64}(:[a-z]+[0-9]*)?", stored) else None


def _version_view(row: Any) -> dict[str, Any]:
    name = base_name(row["file_name"])
    return {"id": str(row["id"]), "ordinal": row["ordinal"], "file_name": name,
            "format": format_label(name), "size_bytes": row["file_size"],
            "content_hash": _digest(row["content_hash"]),
            "parser_version": row["parser_version"], "text_status": "READY" if row["chunks"] else "NO_TEXT",
            "units": row["units"], "chunks": row["chunks"], "embedded_chunks": row["embedded"],
            "warnings": list(row["warnings"] or []), "malware_scan": row["malware_scan"],
            "original_kept": row["original_kept"],
            "imported_by": row["imported_by"], "imported_at": iso(row["imported_at"])}


def _view(row: Any, versions: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": str(row["id"]), "title": row["title_override"] or row["title"], "original_title": row["title"],
            "title_override": row["title_override"], "tags": list(row["tags"]), "notes": row["notes"],
            "classification": row["classification"], "status": row["status"], "created_by": row["created_by"],
            "created_at": iso(row["created_at"]), "updated_by": row["updated_by"], "updated_at": iso(row["updated_at"]),
            "review_on": iso(row["review_on"]),
            "version_count": len(versions), "latest_version": versions[0] if versions else None}


def _versions(session: Session, project: UUID, documents: list[UUID], model: str) -> dict[UUID, list[dict[str, Any]]]:
    found: dict[UUID, list[dict[str, Any]]] = {document: [] for document in documents}
    rows = session.execute(text(_VERSION), {"p": project, "d": documents, "model": model}).mappings()
    for row in rows:
        found[row["project_document_id"]].append(_version_view(row))
    return found


def _title_patterns(words: str) -> list[str]:
    """One ``ILIKE`` pattern for each word, in which the person's own %, _ and backslash are plain characters."""
    return ["%" + re.sub(r"([\\%_])", r"\\\1", word) + "%" for word in words.split()[:10]]


def list_documents(session: Session, project: UUID, *, model: str, status: str = "ACTIVE", limit: int = 50,
                   offset: int = 0, title: str = "", review_due: bool = False) -> dict[str, Any]:
    """``title``: only documents whose title has every one of these words. ``review_due``: the review date has come."""
    values = {"p": project, "s": status, "l": limit, "o": offset, "t": _title_patterns(title)}
    where = ("FROM corpus_project_documents WHERE project_id = :p AND status = :s "
             "AND coalesce(title_override, title) ILIKE ALL(CAST(:t AS text[]))"
             + (" AND review_on <= current_date" if review_due else ""))
    order = "review_on, updated_at DESC, id" if review_due else "updated_at DESC, id"
    rows = session.execute(text(f"SELECT * {where} ORDER BY {order} LIMIT :l OFFSET :o"), values).mappings().all()
    total = session.execute(text(f"SELECT count(*) {where}"), values).scalar_one()
    versions = _versions(session, project, [row["id"] for row in rows], model)
    return {"documents": [_view(row, versions[row["id"]]) for row in rows], "total": total, "limit": limit,
            "offset": offset}


def find_titles(session: Session, projects: list[UUID], patterns: list[str], limit: int) -> list[dict[str, Any]]:
    """Documents of these projects whose title matches every ``ILIKE`` pattern; titles only, never content."""
    title = "COALESCE(title_override, title)"
    clauses = "".join(f" AND {title} ILIKE :t{index}" for index in range(len(patterns)))
    rows = session.execute(text(
        f"SELECT id, project_id, {title} AS title, status FROM corpus_project_documents WHERE project_id = ANY(:p){clauses} "
        "ORDER BY (status = 'ARCHIVED'), updated_at DESC, id LIMIT :limit"),
        {"p": projects, "limit": limit, **{f"t{index}": value for index, value in enumerate(patterns)}}).mappings()
    return [{"id": str(row["id"]), "project_id": str(row["project_id"]), "title": row["title"], "status": row["status"]}
            for row in rows]


def association(session: Session, project: UUID, document: UUID, *, lock: bool = False) -> Any:
    row = session.execute(text("SELECT * FROM corpus_project_documents WHERE id = :d AND project_id = :p"
                               + (" FOR UPDATE" if lock else "")), {"d": document, "p": project}).mappings().first()
    if row is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    return row


def document(session: Session, project: UUID, document_id: UUID, *, model: str) -> dict[str, Any]:
    row = association(session, project, document_id)
    versions = _versions(session, project, [document_id], model)[document_id]
    return {**_view(row, versions), "versions": versions}


# ``Unit.source`` is stored inside the anchor column, which avoids a migration of every installation for a value that
# belongs to the unit and is deleted with it. It never leaves the database as part of an anchor.
SOURCE_KEY = "source_record"


def _anchor(row: Any) -> dict[str, Any]:
    found = {key: value for key, value in (row["anchor"] or {}).items() if key != SOURCE_KEY}
    return found or {"kind": "page", "page": row["page_number"]}


def unit(session: Session, project: UUID, document_id: UUID, ordinal: int, number: int) -> dict[str, Any]:
    """One unit (page, line range, cells, ...) of one version, with its evidence spans and the neighbours' numbers."""
    row = session.execute(text(
        "SELECT x.id, m.id AS membership, x.page_number, x.section, x.normalized_text, x.anchor - 'source_record' AS anchor, m.ordinal, v.page_count "
        "FROM corpus_project_document_versions m JOIN corpus_document_versions v ON v.id = m.document_version_id "
        "JOIN corpus_pages x ON x.document_version_id = v.id "
        "WHERE m.project_id = :p AND m.project_document_id = :d AND m.ordinal = :o AND x.page_number = :n"),
        {"p": project, "d": document_id, "o": ordinal, "n": number}).mappings().first()
    if row is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    spans = session.execute(text("SELECT id, char_start, char_end FROM corpus_evidence_spans WHERE page_id = :x "
                                 "ORDER BY char_start"), {"x": row["id"]}).mappings()
    anchor = _anchor(row)
    return {"document_id": str(document_id), "version": ordinal, "number": number, "unit_count": row["page_count"],
            "section": row["section"], "anchor": anchor, "anchor_label": anchor_label(anchor),
            "text": row["normalized_text"], "evidence": [
                {"id": str(project_view_id(row["membership"], span["id"])), "start": span["char_start"], "end": span["char_end"]} for span in spans]}


def evidence(session: Session, project: UUID, evidence_id: UUID) -> dict[str, Any]:
    """A quotation with everything needed to find it again. Evidence of an older version stays valid."""
    stored = stored_evidence(session, project, evidence_id)
    row = session.execute(text(
        "SELECT e.char_start, e.char_end, x.normalized_text, x.anchor - 'source_record' AS anchor, x.page_number, x.section, m.ordinal, "
        "m.file_name, m.warnings, a.id AS document_id, a.classification, coalesce(a.title_override, a.title) AS title, "
        "EXISTS (SELECT 1 FROM corpus_project_originals o WHERE o.version_id = m.id) AS original_kept, "
        "v.content_hash, (SELECT max(ordinal) FROM corpus_project_document_versions n "
        " WHERE n.project_document_id = a.id) AS latest "
        "FROM corpus_evidence_spans e "
        "JOIN corpus_project_document_versions m ON m.document_version_id = e.document_version_id "
        "JOIN corpus_project_documents a ON a.id = m.project_document_id "
        "JOIN corpus_document_versions v ON v.id = e.document_version_id "
        "JOIN corpus_pages x ON x.id = e.page_id WHERE e.id = :e AND m.project_id = :p"),
        {"e": stored, "p": project}).mappings().first()
    if row is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    anchor = _anchor(row)
    return {"id": str(evidence_id), "document_id": str(row["document_id"]), "title": row["title"],
            "classification": row["classification"], "version": row["ordinal"],
            "original_kept": row["original_kept"], "is_latest_version": row["ordinal"] == row["latest"], "file_name": base_name(row["file_name"]),
            "content_hash": _digest(row["content_hash"]), "unit": row["page_number"], "section": row["section"],
            "anchor": anchor, "anchor_label": anchor_label(anchor), "start": row["char_start"], "end": row["char_end"],
            "page_notes": about_pages(row["warnings"] or ()) if anchor.get("kind") == "page" else [],
            "quote": row["normalized_text"][row["char_start"]:row["char_end"]], "text": row["normalized_text"]}


def reading_order(session: Session, project: UUID, identities: list[UUID], *, limit: int) -> list[dict[str, Any]]:
    """The latest evidence of the named active documents of this project in order, at most ``limit`` of each."""
    rows = session.execute(text(
        "WITH latest AS (SELECT DISTINCT ON (m.project_document_id) m.id AS membership, m.project_document_id, "
        "m.document_version_id, m.file_name, a.classification FROM corpus_project_document_versions m "
        "JOIN corpus_project_documents a ON a.id = m.project_document_id WHERE m.project_id = :p AND a.project_id = :p "
        "AND a.status = 'ACTIVE' AND a.id = ANY(:d) ORDER BY m.project_document_id, m.ordinal DESC) "
        "SELECT * FROM (SELECT l.membership, l.project_document_id, l.file_name, l.classification, e.id, "
        "row_number() OVER (PARTITION BY l.project_document_id ORDER BY c.chunk_order, e.id) AS place FROM latest l "
        "JOIN corpus_chunks c USING (document_version_id) JOIN corpus_evidence_spans e ON e.chunk_id = c.id) found "
        "WHERE place <= :n ORDER BY array_position(CAST(:d AS uuid[]), project_document_id), place"),
        {"p": project, "d": identities, "n": limit}).mappings()
    return [{"evidence_id": str(project_view_id(row["membership"], row["id"])),
             "document_id": str(row["project_document_id"]), "file_name": base_name(row["file_name"]),
             "classification": row["classification"]} for row in rows]


def levels(session: Session, project: UUID, *, identities: list[UUID],
           hashes: list[str]) -> list[tuple[str, DataClassification]]:
    """The recorded level of each named document, and of each document that has (or had) the named content. Content of a
    removed document keeps the level it had, until the project imports it again."""
    rows = session.execute(text(
        "SELECT CAST(id AS text) AS key, classification FROM corpus_project_documents "
        "WHERE project_id = :p AND id = ANY(:d) UNION ALL "
        "SELECT left(v.content_hash, 64), a.classification FROM corpus_project_documents a "
        "JOIN corpus_project_document_versions m ON m.project_document_id = a.id "
        "JOIN corpus_document_versions v ON v.id = m.document_version_id "
        "WHERE a.project_id = :p AND left(v.content_hash, 64) = ANY(:h) UNION ALL "
        "SELECT r.content_hash, r.classification FROM corpus_project_removed_levels r "
        "WHERE r.project_id = :p AND r.content_hash = ANY(:h) AND NOT EXISTS (SELECT 1 "
        "FROM corpus_project_document_versions m JOIN corpus_document_versions v ON v.id = m.document_version_id "
        "WHERE m.project_id = :p AND left(v.content_hash, 64) = r.content_hash)"),
        {"p": project, "d": identities, "h": hashes}).mappings()
    return [(row["key"], DataClassification(row["classification"])) for row in rows]


def _clean(value: str, limit: int) -> str:
    cleaned = value.strip()
    if len(cleaned) > limit or "\0" in cleaned:
        raise KnowledgeError("KNOWLEDGE_REQUEST_INVALID")
    return cleaned


def update_metadata(session: Session, project: UUID, document_id: UUID, *, title: str | None, tags: list[str],
                    notes: str, archived: bool, actor: str) -> None:
    """The whole editable set of one association. No other project's view of the same file changes."""
    association(session, project, document_id, lock=True)
    unique = list(dict.fromkeys(tag for raw in tags if (tag := _clean(raw, MAX_TAG_CHARS))))
    if len(unique) > MAX_TAGS:
        raise KnowledgeError("KNOWLEDGE_REQUEST_INVALID")
    session.execute(text(
        "UPDATE corpus_project_documents SET title_override = :t, tags = CAST(:g AS jsonb), notes = :n, status = :s, "
        "updated_at = now(), updated_by = :a WHERE id = :d"),
        {"t": _clean(title or "", MAX_TITLE) or None, "g": json.dumps(unique), "n": _clean(notes, MAX_NOTES),
         "s": "ARCHIVED" if archived else "ACTIVE", "a": actor, "d": document_id})


def set_review(session: Session, project: UUID, document_id: UUID, review_on: date | None, *, actor: str) -> None:
    """When a person wants to look at this document again, or never. Nothing happens on that day by itself."""
    association(session, project, document_id, lock=True)
    session.execute(text("UPDATE corpus_project_documents SET review_on = :r, updated_at = now(), updated_by = :a "
                         "WHERE id = :d"), {"r": review_on, "a": actor, "d": document_id})


def set_classification(session: Session, project: UUID, document_id: UUID, level: DataClassification, *,
                         floor: DataClassification, actor: str, may_lower: bool) -> None:
    """Change the level of this project's association only. Lowering needs the control token (``may_lower``)."""
    current = DataClassification(association(session, project, document_id, lock=True)["classification"])
    if level.rank < floor.rank:
        raise KnowledgeError("KNOWLEDGE_CLASSIFICATION_BELOW_PROJECT")
    if level.rank < current.rank and not may_lower:
        raise KnowledgeError("KNOWLEDGE_CLASSIFICATION_LOWERING")
    session.execute(text("UPDATE corpus_project_documents SET classification = :c, updated_at = now(), "
                         "updated_by = :a WHERE id = :d"), {"c": level.value, "a": actor, "d": document_id})


def lock_document_content(session: Session, project: UUID, document_id: UUID) -> list[tuple[UUID, str]]:
    """Take the content locks of every version this project holds, in one order, and return (version, hash)."""
    query = text("SELECT v.id, left(v.content_hash, 64) FROM corpus_project_document_versions m "
                 "JOIN corpus_document_versions v ON v.id = m.document_version_id "
                 "WHERE m.project_id = :p AND m.project_document_id = :d ORDER BY v.content_hash")
    rows = [(row[0], str(row[1])) for row in session.execute(query, {"p": project, "d": document_id})]
    for _, content_hash in rows:
        lock_content(session, content_hash)
    return rows
