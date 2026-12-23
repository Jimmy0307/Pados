# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import MetaData, Table, func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .ingestion import cosine_similarity, deterministic_embedding

CORPUS_TABLES = {
    "corpus_sources",
    "corpus_ingestion_batches",
    "corpus_documents",
    "corpus_document_versions",
    "corpus_pages",
    "corpus_chunks",
    "corpus_evidence_spans",
    "corpus_document_relationships",
    "corpus_ingestion_events",
}
MAX_SEARCH_SCAN = 5000
MAX_RESULT_LIMIT = 100


CAPABILITY_REGISTRY: tuple[dict[str, Any], ...] = (
    {
        "capability_id": "corpus.evidence_search",
        "name": "Evidence Search",
        "domain": "corpus",
        "description": "Bounded keyword search with page-level evidence anchors.",
        "input_schema": {"query": "string", "mode": ["keyword"]},
        "output_schema": {"results": "evidence_search_result[]"},
        "required_permissions": ["local_read"],
        "read_write_classification": "READ_ONLY",
        "status": "FOUNDATION_ONLY",
        "version": "1.0.0",
        "validation_status": "UNIT_VALIDATED",
    },
    {
        "capability_id": "corpus.ingestion_pilot",
        "name": "Corpus Ingestion Pilot",
        "domain": "corpus",
        "description": "Explicitly confirmed local ingestion capped at 100 PDF documents from an approved root.",
        "input_schema": {"project_id": "uuid?", "root": "absolute_path", "confirm": "true"},
        "output_schema": {"batch_id": "uuid", "validation_receipt": "object"},
        "required_permissions": ["localhost_only", "approved_root", "explicit_confirmation"],
        "read_write_classification": "GOVERNED_WRITE",
        "status": "FOUNDATION_ONLY",
        "version": "1.0.0",
        "validation_status": "FIXTURE_VALIDATED",
    },
)


def _tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names(schema="public"))


def storage_status(engine: Engine) -> str:
    return "READY" if "corpus_documents" in _tables(engine) else "NOT_MIGRATED"


def _table(engine: Engine, name: str) -> Table:
    if name not in _tables(engine):
        raise LookupError("corpus schema is not migrated")
    return Table(name, MetaData(), schema="public", autoload_with=engine)


def _safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(item) for item in value]
    return str(value)


def _row(row: Mapping[Any, Any]) -> dict[str, Any]:
    return {str(key): _safe(value) for key, value in row.items()}


def _pagination(page: int, page_size: int, total: int) -> dict[str, Any]:
    return {"page": page, "page_size": page_size, "total": total, "has_next": page * page_size < total}


def score_text(query: str, text: str, mode: str) -> float:
    normalized_mode = mode.lower()
    keyword_score = 1.0 if query.casefold() in text.casefold() else 0.0
    semantic_score = max(0.0, cosine_similarity(deterministic_embedding(query), deterministic_embedding(text)))
    if normalized_mode == "keyword":
        return keyword_score
    if normalized_mode == "semantic":
        return semantic_score
    if normalized_mode == "hybrid":
        return (keyword_score * 0.55) + (semantic_score * 0.45)
    raise ValueError("mode must be keyword, semantic, or hybrid")


def batches(engine: Engine, *, page: int, page_size: int, project_id: str | None = None) -> dict[str, Any]:
    if "corpus_ingestion_batches" not in _tables(engine):
        return {"status": "ok", "storage_status": "NOT_MIGRATED", "batches": [], "pagination": _pagination(page, page_size, 0)}
    table = _table(engine, "corpus_ingestion_batches")
    conditions = [table.c.project_id == project_id] if project_id else []
    statement = select(table).order_by(table.c.started_at.desc())
    count_statement = select(func.count()).select_from(table)
    if conditions:
        statement = statement.where(*conditions)
        count_statement = count_statement.where(*conditions)
    with Session(engine) as session:
        total = int(session.execute(count_statement).scalar_one())
        rows = session.execute(statement.limit(page_size).offset((page - 1) * page_size)).mappings().all()
    return {"status": "ok", "storage_status": "READY", "batches": [_row(row) for row in rows], "pagination": _pagination(page, page_size, total)}


def get_batch(engine: Engine, batch_id: str, *, project_id: str) -> dict[str, Any]:
    if "corpus_ingestion_batches" not in _tables(engine):
        raise LookupError("corpus schema is not migrated")
    batch = _table(engine, "corpus_ingestion_batches")
    event = _table(engine, "corpus_ingestion_events")
    with Session(engine) as session:
        item = session.execute(select(batch).where(batch.c.id == batch_id, batch.c.project_id == project_id)).mappings().first()
        if not item:
            raise LookupError("batch not found")
        events = session.execute(select(event).where(event.c.batch_id == batch_id).order_by(event.c.created_at)).mappings().all()
    # The stored document id is shared by every project that holds the document, so it stays inside.
    return {"status": "ok", "batch": _row(item), "events": [
        {key: value for key, value in _row(row).items() if key != "document_id"} for row in events]}


def capabilities() -> dict[str, Any]:
    return {
        "status": "ok",
        "registry_status": "READ_ONLY_PREVIEW",
        "capabilities": [dict(item) for item in CAPABILITY_REGISTRY],
        "boundary": "Generated UI specifications require isolated worktree, tests, browser preview, and human approval before merge.",
    }

def create_batch_stub(*, corpus_root: str, project_id: str | None, requested: int) -> dict[str, Any]:
    return {
        "batch_id": str(uuid4()),
        "project_id": project_id,
        "corpus_root": corpus_root,
        "requested_file_count": requested,
        "status": "DISCOVERED",
        "validation_receipt": {"status": "NOT_RUN", "reason": "schema not migrated or fixture-only run"},
    }
