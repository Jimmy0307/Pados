# SPDX-License-Identifier: AGPL-3.0-only
"""Relationships between two documents of one project.

A person's own statement is stored as CONFIRMED with that person as its author. A deterministic signal (a stated DOI,
a cited DOI, identical text) only ever creates a PROPOSED row that names its signal and points at evidence; it becomes
CONFIRMED or REJECTED when a person decides. A rejected proposal is kept, so the same signal does not ask again.
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pados.corpus.project_ids import project_view_id, stored_evidence
from pados.project_knowledge.documents import association, iso
from pados.project_knowledge.errors import KnowledgeError

MAX_EVIDENCE, MAX_NOTE, MAX_PROPOSALS = 20, 2000, 200


class RelationshipType(StrEnum):
    RELATED = "RELATED"
    CITES = "CITES"
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"
    SAME_WORK = "SAME_WORK"
    DUPLICATE_OF = "DUPLICATE_OF"
    SUPERSEDES = "SUPERSEDES"


# These read the same in both directions, so one stored order keeps A-B and B-A from both existing.
SYMMETRIC = frozenset({RelationshipType.RELATED, RelationshipType.CONTRADICTS, RelationshipType.SAME_WORK,
                       RelationshipType.DUPLICATE_OF})
_LATEST = """
WITH latest AS (
    SELECT DISTINCT ON (m.project_document_id) m.project_document_id AS document, m.document_version_id AS version,
           v.detected_doi, v.normalized_text_hash
    FROM corpus_project_document_versions m JOIN corpus_document_versions v ON v.id = m.document_version_id
    WHERE m.project_id = :p ORDER BY m.project_document_id, m.ordinal DESC)
"""
# signal, type, pairs (left, right), and the text whose passage is the evidence
_SIGNALS: tuple[tuple[str, RelationshipType, str], ...] = (
    ("SHARED_DOI", RelationshipType.SAME_WORK,
     "SELECT a.document, b.document, a.version, b.version, a.detected_doi FROM latest a JOIN latest b "
     "ON a.detected_doi = b.detected_doi AND a.document < b.document"),
    ("CITATION", RelationshipType.CITES,
     "SELECT a.document, b.document, a.version, b.version, b.detected_doi FROM latest b JOIN latest a "
     "ON a.document <> b.document AND a.detected_doi IS DISTINCT FROM b.detected_doi "
     "WHERE b.detected_doi IS NOT NULL AND EXISTS (SELECT 1 FROM corpus_pages x WHERE x.document_version_id = a.version "
     "AND strpos(lower(x.normalized_text), b.detected_doi) > 0)"),
    ("DUPLICATE_TEXT", RelationshipType.DUPLICATE_OF,
     "SELECT a.document, b.document, a.version, b.version, NULL FROM latest a JOIN latest b "
     "ON a.normalized_text_hash = b.normalized_text_hash AND a.document < b.document"),
)


@dataclass(frozen=True)
class NewRelationship:
    left: UUID
    right: UUID
    kind: RelationshipType
    evidence: tuple[UUID, ...] = ()
    note: str = ""

    def ordered(self) -> NewRelationship:
        if self.kind in SYMMETRIC and str(self.left) > str(self.right):
            return NewRelationship(self.right, self.left, self.kind, self.evidence, self.note)
        return self


def _view(row: Any) -> dict[str, Any]:
    return {"id": str(row["id"]), "type": row["relationship_type"], "status": row["status"], "origin": row["origin"],
            "signal": row["signal"], "note": row["note"], "evidence": list(row["evidence"]),
            "left": {"id": str(row["left_document_id"]), "title": row["left_title"]},
            "right": {"id": str(row["right_document_id"]), "title": row["right_title"]},
            "created_by": row["created_by"], "created_at": iso(row["created_at"]), "decided_by": row["decided_by"],
            "decided_at": iso(row["decided_at"])}


_SELECT = ("SELECT r.*, coalesce(l.title_override, l.title) AS left_title, coalesce(o.title_override, o.title) "
           "AS right_title FROM corpus_project_relationships r JOIN corpus_project_documents l "
           "ON l.id = r.left_document_id JOIN corpus_project_documents o ON o.id = r.right_document_id "
           "WHERE r.project_id = :p")


def list_relationships(session: Session, project: UUID, *, document: UUID | None = None) -> list[dict[str, Any]]:
    rows = session.execute(text(
        _SELECT + " AND (CAST(:d AS uuid) IS NULL OR :d IN (r.left_document_id, r.right_document_id)) "
        "ORDER BY (r.status = 'PROPOSED') DESC, r.created_at DESC, r.id LIMIT 500"), {"p": project, "d": document})
    return [_view(row) for row in rows.mappings()]


def get(session: Session, project: UUID, identity: UUID) -> dict[str, Any]:
    row = session.execute(text(_SELECT + " AND r.id = :i"), {"p": project, "i": identity}).mappings().first()
    if row is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    return _view(row)


def _evidence_refs(session: Session, project: UUID, item: NewRelationship) -> list[dict[str, str]]:
    """Every reference must be a passage of one of the two documents that this project can read."""
    if len(item.evidence) > MAX_EVIDENCE:
        raise KnowledgeError("KNOWLEDGE_REQUEST_INVALID")
    stored = {seen: stored_evidence(session, project, seen) for seen in dict.fromkeys(item.evidence)}
    rows = {row[0]: str(row[1]) for row in session.execute(text(
        "SELECT e.id, m.project_document_id FROM corpus_evidence_spans e JOIN corpus_project_document_versions m "
        "ON m.document_version_id = e.document_version_id WHERE e.id = ANY(:e) AND m.project_id = :p "
        "AND m.project_document_id = ANY(:d) FOR SHARE OF m"),  # a cleanup of old versions waits, or this finds nothing
        {"e": [identity for identity in stored.values() if identity], "p": project, "d": [item.left, item.right]})}
    if any(identity not in rows for identity in stored.values()):
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
    return [{"evidence_id": str(seen), "document_id": rows[identity]} for seen, identity in stored.items() if identity]


def _insert(session: Session, project: UUID, item: NewRelationship, refs: list[dict[str, str]], *, actor: str,
            signal: str | None) -> UUID | None:
    return session.execute(text(
        "INSERT INTO corpus_project_relationships(id, project_id, left_document_id, right_document_id, "
        "relationship_type, status, origin, signal, evidence, note, created_by, decided_by, decided_at) VALUES "
        "(:i, :p, :l, :r, :t, :s, :o, :g, CAST(:e AS jsonb), :n, :a, CAST(:d AS text), "
        "CASE WHEN CAST(:d AS text) IS NULL THEN NULL ELSE now() END) "
        "ON CONFLICT (project_id, left_document_id, right_document_id, relationship_type) DO NOTHING RETURNING id"),
        {"i": uuid4(), "p": project, "l": item.left, "r": item.right, "t": item.kind.value,
         "s": "PROPOSED" if signal else "CONFIRMED", "o": "DETERMINISTIC" if signal else "PERSON", "g": signal,
         "e": json.dumps(refs), "n": item.note, "a": actor, "d": None if signal else actor}).scalar()


def create(session: Session, project: UUID, item: NewRelationship, *, actor: str) -> dict[str, Any]:
    item = item.ordered()
    if item.left == item.right or len(item.note) > MAX_NOTE or "\0" in item.note:
        raise KnowledgeError("KNOWLEDGE_REQUEST_INVALID")
    for document in (item.left, item.right):
        association(session, project, document)
    try:
        identity = _insert(session, project, item, _evidence_refs(session, project, item), actor=actor, signal=None)
    except IntegrityError:  # one of the two was removed at the same moment
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND") from None
    if identity is None:
        raise KnowledgeError("KNOWLEDGE_RELATIONSHIP_EXISTS")
    return get(session, project, identity)


def _signal_evidence(session: Session, project: UUID, versions: Sequence[UUID], needle: str | None) -> tuple[UUID, ...]:
    """The passages that show the signal: where the DOI stands, or the first passage of both for identical text."""
    condition = "strpos(lower(x.normalized_text), CAST(:n AS text)) > 0" if needle else "CAST(:n AS text) IS NULL"
    found = [session.execute(text(
        "SELECT m.id, e.id FROM corpus_evidence_spans e JOIN corpus_pages x ON x.id = e.page_id "
        "JOIN corpus_project_document_versions m ON m.document_version_id = e.document_version_id AND m.project_id = :p "
        f"WHERE e.document_version_id = :v AND {condition} "
        "ORDER BY (strpos(lower(substr(x.normalized_text, e.char_start + 1, e.char_end - e.char_start)), "
        "coalesce(CAST(:n AS text), '')) > 0) DESC, x.page_number, e.char_start LIMIT 1"),
        {"v": version, "n": needle, "p": project}).first() for version in versions]
    return tuple(project_view_id(row[0], row[1]) for row in found if row)


def propose(session: Session, project: UUID, *, actor: str) -> int:
    """Look for deterministic signals between the newest versions. Returns how many new proposals were written."""
    created = 0
    for signal, kind, pairs in _SIGNALS:
        rows = session.execute(text(_LATEST + pairs + " ORDER BY 1, 2 LIMIT :n"),
                               {"p": project, "n": MAX_PROPOSALS}).all()
        for left, right, left_version, right_version, needle in rows:
            item = NewRelationship(left, right, kind,
                                   _signal_evidence(session, project, (left_version, right_version), needle)).ordered()
            refs = _evidence_refs(session, project, item)
            created += _insert(session, project, item, refs, actor=actor, signal=signal) is not None
    return created


def decide(session: Session, project: UUID, identity: UUID, *, confirm: bool, actor: str) -> dict[str, Any]:
    """A person's decision on a proposal. The same decision again changes nothing; the opposite one is refused."""
    wanted = "CONFIRMED" if confirm else "REJECTED"
    changed = session.execute(text(
        "UPDATE corpus_project_relationships SET status = :s, decided_by = :a, decided_at = now() "
        "WHERE id = :i AND project_id = :p AND status = 'PROPOSED' RETURNING id"),
        {"s": wanted, "a": actor, "i": identity, "p": project}).scalar()
    current = get(session, project, identity)
    if changed is None and current["status"] != wanted:
        raise KnowledgeError("KNOWLEDGE_RELATIONSHIP_DECIDED")
    return current


def delete(session: Session, project: UUID, identity: UUID) -> None:
    if session.execute(text("DELETE FROM corpus_project_relationships WHERE id = :i AND project_id = :p RETURNING id"),
                       {"i": identity, "p": project}).scalar() is None:
        raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
