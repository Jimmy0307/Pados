# SPDX-License-Identifier: AGPL-3.0-only
"""Extracted units to stored, searchable and quotable content, in one transaction.

The same bytes are stored once. The importing project always gets the same answer whether or not they were stored
before: the file is parsed for every import, and reuse is decided here, silently, under a lock on the content hash.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.corpus.associations import (
    Provenance,
    add_version,
    associate,
    association_holding,
    canonical_for,
    lock_content,
    lock_project,
    new_canonical_document,
)
from pados.corpus.ingestion import chunk_text_pages
from pados.enterprise.classification import DataClassification
from pados.project_knowledge import folders
from pados.project_knowledge.documents import SOURCE_KEY, association
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.extraction import Extraction
from pados.project_knowledge.formats import Format
from pados.project_knowledge.units import Unit, anchor_label

SOURCE_LABEL = "knowledge-import"  # canonical rows never carry a project's file name
# A labelled DOI, or a DOI link that begins its line. A link inside a sentence is what the text refers to.
_DOI_LINE = re.compile(r"(?:\bdoi\s*:\s*|^\s*)(?:https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[^\s\"<>|,;]+)",
                       re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class NewContent:
    item: Format
    content_hash: str
    size: int
    extraction: Extraction


@dataclass(frozen=True)
class _Page:
    page_number: int
    normalized_text: str
    section: str | None


def normalized(unit: Unit) -> str:
    """Collapsed white space; line breaks stay, because rows and lines are what an anchor points at."""
    lines = (" ".join(line.replace("\u00ad", "").replace("\0", "").split()) for line in unit.text.split("\n"))
    return " ".join(line for line in lines if line) if unit.anchor.get("kind") == "page" and "source" not in unit.anchor \
        else "\n".join(lines).strip("\n")


def own_doi(units: Sequence[Unit]) -> str | None:
    """The DOI a document states for itself: labelled as one, in its first unit. A DOI in a reference list is not it."""
    match = _DOI_LINE.search(units[0].text) if units else None
    return match[1].rstrip(".)]}").lower() if match else None


def text_hash(pages: Sequence[_Page]) -> str:
    joined = " ".join(" ".join(page.normalized_text.split()) for page in pages)
    return hashlib.sha256(joined.encode()).hexdigest()


def unit_hash(units: Sequence[Unit]) -> str:
    return text_hash([_Page(number, normalized(unit), unit.section) for number, unit in enumerate(units, start=1)])


def _store_units(session: Session, document: UUID, version: UUID, units: Sequence[Unit]) -> None:
    pages = [_Page(number, normalized(unit), unit.section) for number, unit in enumerate(units, start=1)]
    page_ids = {page.page_number: uuid4() for page in pages}
    session.execute(text(
        "INSERT INTO corpus_pages(id, document_id, document_version_id, page_number, section, text_content, "
        "normalized_text, char_start, char_end, anchor) VALUES (:i, :d, :v, :n, :s, :r, :t, 0, :e, CAST(:a AS jsonb))"),
        [{"i": page_ids[page.page_number], "d": document, "v": version, "n": page.page_number, "s": page.section,
          "r": unit.text.replace("\0", ""), "t": page.normalized_text, "e": len(page.normalized_text),
          "a": json.dumps(unit.anchor if unit.source is None else {**unit.anchor, SOURCE_KEY: unit.source})} for page, unit in zip(pages, units, strict=True)])
    chunks = [(uuid4(), chunk) for chunk in chunk_text_pages(pages)]
    if chunks:
        rows = [{"i": identity, "d": document, "v": version, "x": page_ids[chunk.page_number], "o": chunk.chunk_order,
                 "s": chunk.section, "a": chunk.char_start, "z": chunk.char_end, "t": chunk.normalized_text,
                 "k": chunk.token_estimate, "e": uuid4(), "q": chunk.text[:600],
                 "l": anchor_label(units[chunk.page_number - 1].anchor)} for identity, chunk in chunks]
        session.execute(text(
            "INSERT INTO corpus_chunks(id, document_id, document_version_id, page_id, chunk_order, section, char_start, "
            "char_end, normalized_text, token_estimate, embedding_status) "
            "VALUES (:i, :d, :v, :x, :o, :s, :a, :z, :t, :k, 'PUBLISHED')"), rows)
        session.execute(text(
            "INSERT INTO corpus_evidence_spans(id, document_id, document_version_id, page_id, chunk_id, section, "
            "char_start, char_end, quoted_text, anchor_label) VALUES (:e, :d, :v, :x, :i, :s, :a, :z, :q, :l)"), rows)
    session.execute(text(
        "UPDATE corpus_document_versions SET page_count = :n, normalized_text_hash = :h, detected_doi = :o, "
        "extraction_status = 'PUBLISHED' WHERE id = :v"),
        {"n": len(pages), "h": text_hash(pages), "o": own_doi(units), "v": version})


def _new_version(session: Session, document: UUID, key: str, content: NewContent) -> UUID:
    version = uuid4()
    session.execute(text(
        "INSERT INTO corpus_document_versions(id, document_id, content_hash, file_size, mime_type, parser_version, "
        "extraction_status, source_path, warnings) VALUES (:i, :d, :h, :z, :m, :r, 'PARSED', :s, CAST(:w AS jsonb))"),
        {"i": version, "d": document, "h": key, "z": content.size, "m": content.item.media_type,
         "r": content.extraction.parser_version, "s": SOURCE_LABEL, "w": json.dumps(list(content.extraction.warnings))})
    _store_units(session, document, version, content.extraction.units)
    return version


def _exact(content: NewContent) -> bool:
    """The reading keeps the cells or lines of the file for tools (``Unit.source``)."""
    return all(unit.source is not None for unit in content.extraction.units)


def _stored_units(session: Session, key: str) -> list[tuple[UUID, str, dict[str, Any], Any]]:
    """(page id, text, anchor, source) of every unit that is stored under a key."""
    rows = session.execute(text(
        "SELECT x.id, x.normalized_text, x.anchor FROM corpus_pages x JOIN corpus_document_versions v "
        "ON v.id = x.document_version_id WHERE v.content_hash = :h ORDER BY x.page_number"), {"h": key}).all()
    return [(row[0], row[1], {name: value for name, value in (row[2] or {}).items() if name != SOURCE_KEY},
             (row[2] or {}).get(SOURCE_KEY)) for row in rows]


def _stored_key(session: Session, content: NewContent) -> str:
    """The digest, or digest:name when the same bytes were already stored with another reading.

    ``notes.txt`` and ``notes.md`` with equal bytes have different units and anchors. Handing the second project the
    first one's reading would be wrong for it, and would show that somebody else had imported the bytes. The same holds for
    a spreadsheet that an earlier parser read differently: citations point at the old text, so it stays as it is.
    """
    taken = session.execute(text("SELECT mime_type FROM corpus_document_versions WHERE content_hash = :h"),
                            {"h": content.content_hash}).scalar()
    same = taken is None or taken == content.item.media_type
    key = content.content_hash if same else f"{content.content_hash}:{content.item.kind}"
    stored = _stored_units(session, key) if _exact(content) else []
    now = [(normalized(unit), unit.anchor) for unit in content.extraction.units]
    if not stored or [(words, anchor) for _, words, anchor, _ in stored] == now:
        return key
    return f"{content.content_hash}:{content.item.kind}{content.extraction.parser_version.rpartition('-')[2]}"


def _existing_version(session: Session, key: str, content: NewContent) -> UUID | None:
    row = session.execute(text(
        "SELECT v.id, v.document_id, EXISTS (SELECT 1 FROM corpus_pages x WHERE x.document_version_id = v.id) "
        "FROM corpus_document_versions v WHERE v.content_hash = :h"), {"h": key}).first()
    if row is None:
        return None
    session.execute(text(  # the operator import does not record these two; they come from this project's own reading
        "UPDATE corpus_document_versions SET detected_doi = :o, normalized_text_hash = :t "
        "WHERE id = :v AND normalized_text_hash IS NULL"),
        {"v": row[0], "o": own_doi(content.extraction.units), "t": unit_hash(content.extraction.units)})
    if not row[2]:  # stored earlier without text (a scan before OCR was available): this import fills it in
        _store_units(session, row[1], row[0], content.extraction.units)
    return UUID(str(row[0]))


@dataclass(frozen=True)
class FolderPlace:
    """Where a file of a chosen folder lies, and the level of its project now."""

    folder: str
    path: str
    floor: DataClassification


def _agree_on_level(session: Session, project: UUID, document: UUID, floor: DataClassification,
                    chosen: DataClassification) -> None:
    """Refuse a level that is stricter than the document has now; it is locked until the transaction ends."""
    recorded = DataClassification(association(session, project, document, lock=True)["classification"])
    folders.level_for(floor, recorded, chosen)


def _target_of(session: Session, project: UUID, place: FolderPlace, chosen: DataClassification) -> UUID | None:
    """The document of this file now: another import of the same path may have made it since this one was accepted."""
    lock_project(session, project, "folder")
    target = folders.target_of(session, project, place.folder, place.path)
    if target:
        _agree_on_level(session, project, target, place.floor, chosen)
    return target


def _keep_source(session: Session, key: str, content: NewContent) -> None:
    """Store the cells and lines of this reading next to the same text. An earlier parser kept none, or other ones."""
    if not _exact(content):
        return
    changed = [{"i": page, "a": json.dumps({SOURCE_KEY: unit.source})} for (page, _, _, source), unit in
               zip(_stored_units(session, key), content.extraction.units, strict=True) if source != unit.source]
    if changed:
        session.execute(text("UPDATE corpus_pages SET anchor = anchor || CAST(:a AS jsonb) WHERE id = :i"), changed)


_OWN = """
    SELECT m.id, m.project_document_id, m.parser_version, v.content_hash FROM corpus_project_document_versions m
    JOIN corpus_document_versions v ON v.id = m.document_version_id
    WHERE m.project_id = :p AND left(v.content_hash, 64) = :h AND v.mime_type = :m ORDER BY m.ordinal DESC"""


def read_again(session: Session, project: UUID, content: NewContent, provenance: Provenance, target: UUID | None,
               floor: DataClassification, place: FolderPlace | None = None) -> tuple[UUID, str] | None:
    """(document, outcome) when this project imported these bytes with an earlier parser and tools need a new reading.

    Only the project's own rows decide, so it never learns that another project imported the file again. The same text gets
    its cells and lines (READ_AGAIN); a text that the parser now reads differently is a new version of the document. The
    level and the place in a folder count as in ``publish``; bytes that another document than ``target`` holds are left to it.
    """
    lock_content(session, content.content_hash)
    own = session.execute(text(_OWN), {"p": project, "h": content.content_hash, "m": content.item.media_type}).all()
    version = content.extraction.parser_version
    if not own or not _exact(content) or any(row[2] == version for row in own):
        return None
    key = _stored_key(session, content)
    mine = next((row for row in own if row[3] == key), None)
    document = UUID(str((mine or own[0])[1]))
    if target and not place and target != document:
        return None
    if place:
        lock_project(session, project, "folder")
    _agree_on_level(session, project, document, floor, provenance.classification)
    if mine is None:
        canonical = association(session, project, document)["document_id"]
        _attach(session, project, content, provenance, document, canonical, key)
    else:
        _keep_source(session, key, content)
        session.execute(text("UPDATE corpus_project_document_versions SET parser_version = :r, warnings = CAST(:w AS jsonb) "
                             "WHERE id = :i"), {"r": version, "w": json.dumps(list(provenance.warnings)), "i": mine[0]})
    if place:
        folders.record(session, project, place.folder, place.path, document)
    return document, "NEW_VERSION" if mine is None else "READ_AGAIN"


def _attach(session: Session, project: UUID, content: NewContent, provenance: Provenance, target: UUID | None,
            canonical: UUID | None, key: str) -> UUID:
    version = _existing_version(session, key, content)
    if canonical is None:
        # The canonical title is the document's own, never the file name one project happened to use.
        title = content.extraction.title or "Untitled document"
        canonical = (canonical_for(session, project, version, title) if version
                     else new_canonical_document(session, title, authors=content.extraction.authors))
    if version is None:
        version = _new_version(session, canonical, key, content)
    document = target or associate(session, project, canonical, provenance)
    add_version(session, project, document, version, provenance)
    _keep_source(session, key, content)  # another project may have stored the same text before it was kept
    return document


def publish(session: Session, project: UUID, content: NewContent, provenance: Provenance, target: UUID | None,
            place: FolderPlace | None = None) -> tuple[UUID, bool]:
    """Store the content (once) and give the project its version. Returns (document, whether it existed before)."""
    lock_content(session, content.content_hash)
    if held := association_holding(session, project, content.content_hash):
        raise KnowledgeError("KNOWLEDGE_ALREADY_IN_PROJECT", document_id=str(held))
    if place:
        target = _target_of(session, project, place, provenance.classification)
    canonical = association(session, project, target, lock=True)["document_id"] if target else None
    document = _attach(session, project, content, provenance, target, canonical, _stored_key(session, content))
    if place:
        folders.record(session, project, place.folder, place.path, document)
    return document, target is not None
