# SPDX-License-Identifier: AGPL-3.0-only
"""Embeddings of a project's passages, and reindexing.

Reindexing only fills what is missing for the current model, in small committed batches. Running it twice changes
nothing, and a run that was cut short continues where it stopped. Evidence ids and text never change.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.project_knowledge.tools import NOT_INSTALLED, PORT_CODES, TEXT_REFUSED, LocalModel, ToolError, load_tools

INSTALL_COMMAND = "pados model embedding install"
EMBEDDING_PIN = "arctic-embed-m-v2-int8"
BATCH = 32
# Below this the pinned model finds "nothing related". Chosen with scripts/benchmarks/embedding_model_benchmark.py: it keeps
# the right document for 51 of 56 questions and refuses 14 of 16 that nothing answers. Another model needs another value.
MINIMUM_SIMILARITY = 0.28
# Reasons that mean "no usable model on this computer". Search then works by keyword, which is not a failed job.
NO_MODEL = PORT_CODES | {"ENGINE_NOT_INSTALLED", "ENGINE_PLATFORM_UNSUPPORTED", "ENGINE_NEEDS_VC_RUNTIME",
                         "EMBEDDING_DISABLED", "MODEL_DIR_MISSING", "MODEL_FILE_MISSING"}

_NOT_THE_TEXTS = frozenset({"LOCAL_MODEL_BUSY", "MODEL_WORKER_RESTING"})


@dataclass(frozen=True)
class _Version:
    membership: UUID
    canonical: UUID
    embedded: int
    chunks: int


class Embedder(Protocol):
    @property
    def model(self) -> str: ...

    @property
    def minimum_similarity(self) -> float: ...

    def unavailable(self) -> str | None: ...

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]: ...

    def embed_query(self, text: str) -> tuple[float, ...]: ...


class LocalEmbedder:
    """The pinned local model (multilingual). A person installs it: ``pados model embedding install``."""

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = enabled
        self._engine: LocalModel | None = None
        self._missing: str | None = None
        try:
            self._engine = load_tools().models.embedder(EMBEDDING_PIN)
        except ToolError as exc:
            self._missing = exc.code

    @property
    def model(self) -> str:
        return EMBEDDING_PIN

    @property
    def minimum_similarity(self) -> float:
        return MINIMUM_SIMILARITY

    def unavailable(self) -> str | None:
        if not self._enabled:
            return "EMBEDDING_DISABLED"
        return self._engine.unavailable() if self._engine is not None else self._missing

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        if self._engine is None:
            raise ToolError(self._missing or NOT_INSTALLED)
        return self._engine.embed(texts)

    def embed_query(self, text: str) -> tuple[float, ...]:
        if self._engine is None:
            raise ToolError(self._missing or NOT_INSTALLED)
        return self._engine.embed_query(text)


def vectors_of(embedder: Embedder, texts: Sequence[str]) -> tuple[dict[int, tuple[float, ...]], str | None]:
    """By place, and why some are missing. After a batch that failed each text is tried alone: one that the model cannot
    read must not keep the others from being found. ``TEXT_REFUSED`` says that nothing else is missing."""
    if not texts:
        return {}, None
    try:
        return dict(enumerate(embedder.embed(texts))), None
    except ToolError as exc:
        if len(texts) == 1 or exc.code in _NOT_THE_TEXTS:
            return {}, exc.code
    found: dict[int, tuple[float, ...]] = {}
    reason, refused = None, False
    for place, item in enumerate(texts):
        if stop := embedder.unavailable():
            return found, stop
        try:
            found[place] = embedder.embed([item])[0]
        except ToolError as exc:
            if exc.code in _NOT_THE_TEXTS:
                return found, exc.code
            if exc.code == TEXT_REFUSED:
                refused = True
            else:
                reason = exc.code
    return found, reason or (TEXT_REFUSED if refused else None)


def installed_embedding() -> dict[str, Any]:
    """The one model that search by meaning uses here, and whether it is installed. No setting chooses another."""
    reason = LocalEmbedder().unavailable()
    return {"model": EMBEDDING_PIN, "installed": reason is None, "reason": reason}


def query_vector(embedder: Embedder, query: str) -> tuple[tuple[float, ...] | None, str | None]:
    """The vector of a question, or why there is none: a search then goes on with the keywords."""
    if reason := embedder.unavailable():
        return None, reason
    try:
        return embedder.embed_query(query), None
    except ToolError as exc:
        return None, exc.code


def component_view() -> dict[str, Any] | None:
    """The optional download behind semantic search, for the page: no folder, because a paired phone may look at it."""
    try:
        status = load_tools().models.component().status()
    except ToolError:
        return None
    return {"model": status.model, "state": status.reason or "INSTALLED", "command": INSTALL_COMMAND,
            "download_bytes": status.download_bytes, "installed_bytes": status.installed_bytes,
            "parts": [{"kind": part.kind, "name": part.name, "version": part.version, "license": part.license,
                       "source": part.url, "bytes": part.bytes} for part in status.parts]}


def index_state(session: Session, project: UUID, model: str) -> dict[str, int]:
    """How many of the project's passages the current model has read, and how many only another model has."""
    row = session.execute(text(
        "SELECT coalesce(sum(n.chunks), 0), "
        "coalesce(sum(least(m.embedded_chunks, n.chunks)) FILTER (WHERE m.embedded_model = :m), 0), "
        "coalesce(sum(least(m.embedded_chunks, n.chunks)) FILTER (WHERE m.embedded_model <> :m), 0) "
        "FROM corpus_project_document_versions m CROSS JOIN LATERAL (SELECT count(*) AS chunks FROM corpus_chunks c "
        "WHERE c.document_version_id = m.document_version_id) n WHERE m.project_id = :p"),
        {"p": project, "m": model}).one()
    return {"passages": int(row[0]), "indexed": int(row[1]), "other_model": int(row[2])}


def vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(repr(value) for value in vector) + "]"


def _versions(session: Session, project: UUID, document: UUID | None, model: str) -> list[_Version]:
    rows = session.execute(text(
        "SELECT m.id, m.document_version_id, CASE WHEN m.embedded_model = :m THEN m.embedded_chunks ELSE 0 END, "
        "(SELECT count(*) FROM corpus_chunks c WHERE c.document_version_id = m.document_version_id) "
        "FROM corpus_project_document_versions m WHERE m.project_id = :p "
        "AND (CAST(:d AS uuid) IS NULL OR m.project_document_id = :d) ORDER BY m.imported_at DESC, m.id"),
        {"p": project, "d": document, "m": model})
    return [_Version(*row) for row in rows]


def _store(session: Session, version: _Version, model: str, reached: int, chunks: Sequence[UUID],
           vectors: Sequence[Sequence[float]]) -> None:
    if chunks:
        session.execute(text(  # a passage purged meanwhile is skipped; one that is already embedded is kept
            "INSERT INTO corpus_chunk_embeddings(chunk_id, model, embedding) SELECT c.id, :m, CAST(:v AS vector) "
            "FROM corpus_chunks c WHERE c.id = :i ON CONFLICT DO NOTHING"),
            [{"i": chunk, "m": model, "v": vector_literal(vector)} for chunk, vector in zip(chunks, vectors, strict=True)])
    session.execute(text("UPDATE corpus_project_document_versions SET embedded_model = :m, embedded_chunks = :n "
                         "WHERE id = :i"), {"m": model, "n": reached, "i": version.membership})
    session.commit()


def embed_missing(session: Session, project: UUID, document: UUID | None, embedder: Embedder,
                  progress: Callable[[int, int], None]) -> str | None:
    """Embed what this project has not embedded yet, committing batch by batch.

    Returns the reason when the model cannot be used, or ``TEXT_REFUSED`` when it read everything but some passages. The count is the project's own: vectors that exist only because
    another project embedded the same text are computed again, so neither speed nor progress reveals that project.
    """
    if reason := embedder.unavailable():
        return reason
    versions = _versions(session, project, document, embedder.model)
    done, total = sum(item.embedded for item in versions), sum(item.chunks for item in versions)
    skipped = None
    progress(done, total)
    for version in versions:
        for start in range(version.embedded, version.chunks, BATCH):
            rows = session.execute(text(
                "SELECT id, normalized_text FROM corpus_chunks WHERE document_version_id = :v "
                "ORDER BY chunk_order, id OFFSET :o LIMIT :n"),
                {"v": version.canonical, "o": start, "n": BATCH}).all()
            session.commit()  # no transaction stays open while the model computes
            found, reason = vectors_of(embedder, [row[1] for row in rows])
            if reason not in (None, TEXT_REFUSED):
                return reason
            skipped = skipped or reason
            if rows:
                _store(session, version, embedder.model, start + len(rows), [rows[place][0] for place in found], list(found.values()))
            done += len(rows)
            progress(done, total)
    return skipped
