# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import MetaData, Table, inspect, null, select, text
from sqlalchemy.orm import Session

from pados.corpus.associations import (
    Provenance,
    add_version,
    associate,
    canonical_for,
    lock_content,
    project_classification,
)
from pados.corpus.ingestion import IngestionState, transition
from pados.enterprise.classification import DataClassification


def _table(session: Session, name: str) -> Table:
    return Table(name, MetaData(), schema="public", autoload_with=session.bind)


@dataclass(frozen=True)
class _Held:
    """A stored version with the same bytes. ``own`` says whether THIS project already imported it."""

    version_id: UUID
    own: bool
    own_batch: str


def _known_versions(session: Session, documents: list[dict[str, Any]], project_id: str | None) -> dict[str, _Held]:
    hashes = sorted({str(item["content_hash"]) for item in documents
                     if item.get("content_hash") and item.get("status") == "PUBLISHED"})
    for content_hash in hashes:  # sorted: two batches with the same files take the locks in the same order
        lock_content(session, content_hash)
    if not hashes:
        return {}
    rows = session.execute(text(
        "SELECT v.content_hash, v.id, m.id IS NOT NULL, b.id::text FROM corpus_document_versions v "
        "LEFT JOIN corpus_project_document_versions m ON m.document_version_id = v.id "
        "AND m.project_id = CAST(:p AS uuid) "
        "LEFT JOIN corpus_ingestion_batches b ON b.id = v.ingestion_batch_id AND b.project_id = CAST(:p AS uuid) "
        "WHERE v.content_hash = ANY(:h)"), {"p": project_id, "h": hashes}).all()
    return {str(row[0]): _Held(UUID(str(row[1])), bool(row[2]) or project_id is None, str(row[3] or ""))
            for row in rows}


def _as_duplicate(item: dict[str, Any]) -> dict[str, Any]:
    """``item`` recorded as a duplicate: its events up to HASHED, no pages, no chunks and no second content hash."""
    reason = "EXACT_DUPLICATE_EXISTING_VERSION"
    kept = [event for event in item["events"] if event["to_state"] in {"DISCOVERED", "REGISTERED", "HASHED"}]
    steps = (transition(IngestionState.HASHED, IngestionState.DUPLICATE_CHECKED, detail=reason),
             transition(IngestionState.DUPLICATE_CHECKED, IngestionState.DUPLICATE, detail=reason))
    checked = [{"from_state": step.from_state.value if step.from_state else None, "to_state": step.to_state.value,
                "event_type": step.event_type, "detail": step.detail} for step in steps]
    dropped = {"content_hash", "page_records", "chunks"}
    return {**{key: value for key, value in item.items() if key not in dropped}, "status": "DUPLICATE",
            "extraction_status": "DUPLICATE", "events": [*kept, *checked]}


def _without_known_content(result: dict[str, Any], own: dict[str, _Held]) -> list[dict[str, Any]]:
    return [_as_duplicate(item) if item.get("status") == "PUBLISHED" and str(item.get("content_hash")) in own else item
            for item in result["documents"]]


def _associate_item(session: Session, item: dict[str, Any], *, project_id: str, document_id: UUID, version_id: UUID,
                    classification: DataClassification) -> None:
    provenance = Provenance(file_name=str(item["path"]), title=str(item.get("title") or Path(item["path"]).stem),
                            actor="corpus-operator", classification=classification,
                            warnings=tuple(str(warning) for warning in item.get("warnings", [])))
    association = associate(session, UUID(project_id), document_id, provenance)
    add_version(session, UUID(project_id), association, version_id, provenance)


def _insert_events(session: Session, event: Table, item: dict[str, Any], batch_id: UUID, document_id: UUID) -> None:
    for event_item in item.get("events", []):
        session.execute(event.insert().values(id=UUID(bytes=hashlib.sha256(f"event:{batch_id}:{document_id}:{event_item['to_state']}:{event_item.get('detail', '')}".encode()).digest()[:16]), batch_id=batch_id, document_id=document_id, from_state=event_item.get("from_state"), to_state=event_item["to_state"], event_type=event_item["event_type"], detail=event_item.get("detail")))


def persist_pilot_result(
    session: Session,
    result: dict[str, Any],
    *,
    corpus_root: str | Path,
    project_id: str | None,
) -> str:
    """Persist a validated pipeline result through the service layer only."""
    batch = _table(session, "corpus_ingestion_batches")
    source = _table(session, "corpus_sources")
    document = _table(session, "corpus_documents")
    version = _table(session, "corpus_document_versions")
    page = _table(session, "corpus_pages")
    chunk = _table(session, "corpus_chunks")
    evidence = _table(session, "corpus_evidence_spans")
    event = _table(session, "corpus_ingestion_events")
    association = _table(session, "corpus_project_documents")
    receipt = result["receipt"]
    embedding_policy = str(receipt.get("embedding_policy", "FIXTURE_VALIDATION_ONLY"))
    embedding_model = str(
        receipt.get(
            "embedding_model",
            "pados-deterministic-hash-32"
            if embedding_policy == "FIXTURE_VALIDATION_ONLY"
            else "KEYWORD_ONLY",
        )
    )
    held = _known_versions(session, result["documents"], project_id)
    known = {content_hash: item for content_hash, item in held.items() if item.own}
    documents = _without_known_content(result, known)
    if known:  # only the documents this project holds are duplicates; the new ones in the same batch are stored
        accepted = [item for item in documents if item["status"] == "PUBLISHED"]
        receipt.update(
            accepted=len(accepted), duplicate=receipt["duplicate"] + receipt["accepted"] - len(accepted),
            parsed_pages=sum(int(item["pages"]) for item in accepted),
            searchable_chunks=sum(len(item["chunks"]) for item in accepted),
            idempotency="PARTIAL_DUPLICATE_NEW_CONTENT_PUBLISHED" if accepted else "EXACT_DUPLICATE_EXISTING_VERSION")
        if not accepted:
            own = [item.own_batch for item in known.values() if item.own_batch]
            session.rollback()  # nothing was written; the content locks are released
            return own[0] if own else ""  # another project's batch id is never returned
    batch_id = UUID(result["batch_id"])
    session.execute(
        batch.insert().values(
            id=batch_id,
            project_id=UUID(project_id) if project_id else None,
            corpus_root=str(corpus_root),
            requested_file_count=receipt["requested_file_count"],
            discovered_file_count=receipt["discovered_file_count"],
            accepted_file_count=receipt["accepted"],
            duplicate_count=receipt["duplicate"],
            failed_count=receipt["failed"],
            quarantined_count=receipt["quarantined"],
            ocr_required_count=receipt["ocr_required"],
            parsed_page_count=receipt["parsed_pages"],
            searchable_chunk_count=receipt["searchable_chunks"],
            embedding_completion=receipt["embedding_completion"],
            parser_version="pypdf",
            embedding_model=embedding_model,
            status="VALIDATED",
            warnings=[],
            validation_receipt=receipt,
        )
    )
    root = Path(corpus_root).resolve()
    level = project_classification(session, UUID(project_id)) if project_id else DataClassification.RESTRICTED
    for item in documents:
        document_id = UUID(item["document_id"])
        version_id = UUID(item["version_id"])
        relative_path = item["path"]
        status = item["status"]
        existing_source = None
        if project_id:
            existing_source = session.execute(
                select(document.c.id, document.c.source_id)
                .select_from(document.join(source, document.c.source_id == source.c.id)
                             .join(association, association.c.document_id == document.c.id))
                .where(
                    association.c.project_id == UUID(project_id),
                    source.c.registered_root == str(root),
                    source.c.relative_path == relative_path,
                )
                .order_by(document.c.updated_at.desc())
                .limit(1)
            ).first()
        if existing_source:
            document_id = UUID(str(existing_source[0]))
        stored = held.get(str(item.get("content_hash"))) if status == "PUBLISHED" and project_id else None
        if stored is not None and project_id:
            # The same bytes are already stored. This project gets its own association with them, and its receipt
            # says exactly what it says for new content: that another project holds them is never reported.
            if not existing_source:
                document_id = canonical_for(session, UUID(project_id), stored.version_id, str(item.get("title") or ""))
            _associate_item(session, item, project_id=project_id, document_id=document_id,
                            version_id=stored.version_id, classification=level)
            _insert_events(session, event, item, batch_id, document_id)
            continue
        if not existing_source:
            source_id = UUID(bytes=hashlib.sha256(f"{batch_id}:{relative_path}".encode()).digest()[:16])
            session.execute(source.insert().values(id=source_id, source_type="LOCAL_APPROVED_ROOT", registered_root=str(root), relative_path=relative_path, status="REGISTERED"))
            session.execute(document.insert().values(id=document_id, canonical_title=item.get("title") or Path(relative_path).stem, authors=item.get("authors", []), publication_year=item.get("publication_year"), journal_or_venue=item.get("venue"), doi=item.get("doi"), source_id=source_id, status=status))
        session.execute(version.insert().values(id=version_id, document_id=document_id, ingestion_batch_id=batch_id, content_hash=item.get("content_hash") or "fixture:" + str(version_id), file_size=item.get("file_size", 0), source_path=relative_path, extraction_status=item.get("extraction_status") or status, page_count=item.get("pages", 0), warnings=item.get("warnings", []), parser_version="pypdf"))
        if project_id:
            _associate_item(session, item, project_id=project_id, document_id=document_id, version_id=version_id,
                            classification=level)
        page_ids: dict[int, UUID] = {}
        for page_item in item.get("page_records", []):
            page_id = UUID(page_item["page_id"])
            page_ids[int(page_item["page_number"])] = page_id
            session.execute(page.insert().values(id=page_id, document_id=document_id, document_version_id=version_id, page_number=page_item["page_number"], section=page_item.get("section"), text_content=page_item.get("text", ""), normalized_text=page_item.get("normalized_text", ""), char_start=page_item.get("char_start", 0), char_end=page_item.get("char_end", 0)))
        for chunk_item in item.get("chunks", []):
            chunk_id = UUID(chunk_item["chunk_id"])
            page_id = page_ids[int(chunk_item["page_number"])]
            embedding = null() if embedding_policy == "KEYWORD_ONLY" else chunk_item.get("embedding")
            session.execute(chunk.insert().values(id=chunk_id, document_id=document_id, document_version_id=version_id, page_id=page_id, chunk_order=chunk_item.get("chunk_order", 0), section=chunk_item.get("section"), char_start=chunk_item.get("char_start", 0), char_end=chunk_item.get("char_end", 0), normalized_text=chunk_item.get("text", ""), token_estimate=chunk_item.get("token_estimate", 0), embedding=embedding, embedding_status="PUBLISHED" if embedding_policy == "KEYWORD_ONLY" else "READY"))
            session.execute(evidence.insert().values(id=UUID(bytes=hashlib.sha256(f"evidence:{chunk_id}".encode()).digest()[:16]), document_id=document_id, document_version_id=version_id, page_id=page_id, chunk_id=chunk_id, section=chunk_item.get("section"), char_start=chunk_item.get("char_start", 0), char_end=chunk_item.get("char_end", 0), quoted_text=chunk_item.get("text", "")[:600], anchor_label=f"page-{chunk_item['page_number']}-span-{chunk_item.get('char_start', 0)}-{chunk_item.get('char_end', 0)}"))
        _insert_events(session, event, item, batch_id, document_id)
    bind = session.get_bind()
    if "audit_events" in inspect(bind).get_table_names(schema="public"):
        audit = _table(session, "audit_events")
        session.execute(audit.insert().values(id=UUID(bytes=hashlib.sha256(f"audit:{batch_id}".encode()).digest()[:16]), entity_type="corpus_ingestion_batch", entity_id=batch_id, event_type="CORPUS_INGESTION_PUBLISHED", actor="web_control_center", before_state={}, after_state=receipt))
    session.commit()
    return str(batch_id)
