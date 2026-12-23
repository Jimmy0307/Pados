# SPDX-License-Identifier: AGPL-3.0-only
"""Embeddings of a project's passages, and reindexing.

Reindexing only fills what is missing for the current model, in small committed batches. Running it twice changes
nothing, and a run that was cut short continues where it stopped. Evidence ids and text never change.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.project_knowledge.tools import NOT_INSTALLED, PORT_CODES, LocalModel, ToolError, load_tools

EMBEDDING_PIN = "bge-small-en-v1.5-onnx-q"
BATCH = 32
# Below this the pinned model finds "nothing related". Measured by scripts/benchmarks/knowledge_retrieval_benchmark.py:
# the best passage for questions the documents do not answer reached 0.586, the weakest right one 0.659.
MINIMUM_SIMILARITY = 0.6
# Reasons that mean "no usable model on this computer". Search then works by keyword, which is not a failed job.
NO_MODEL = PORT_CODES | {"ENGINE_NOT_INSTALLED", "EMBEDDING_DISABLED", "MODEL_DIR_MISSING", "MODEL_FILE_MISSING"}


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


class LocalEmbedder:
    """The pinned local model (English). Its files are verified, only ever read, and never downloaded by PADOS."""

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


def _store(session: Session, version: _Version, model: str, start: int, chunks: Sequence[UUID],
           vectors: Sequence[Sequence[float]]) -> None:
    session.execute(text(  # a passage purged meanwhile is skipped; one that is already embedded is kept
        "INSERT INTO corpus_chunk_embeddings(chunk_id, model, embedding) SELECT c.id, :m, CAST(:v AS vector) "
        "FROM corpus_chunks c WHERE c.id = :i ON CONFLICT DO NOTHING"),
        [{"i": chunk, "m": model, "v": vector_literal(vector)} for chunk, vector in zip(chunks, vectors, strict=True)])
    session.execute(text("UPDATE corpus_project_document_versions SET embedded_model = :m, embedded_chunks = :n "
                         "WHERE id = :i"), {"m": model, "n": start + len(chunks), "i": version.membership})
    session.commit()


def embed_missing(session: Session, project: UUID, document: UUID | None, embedder: Embedder,
                  progress: Callable[[int, int], None]) -> str | None:
    """Embed what this project has not embedded yet, committing batch by batch.

    Returns the reason when the model cannot be used. The count is the project's own: vectors that exist only because
    another project embedded the same text are computed again, so neither speed nor progress reveals that project.
    """
    if reason := embedder.unavailable():
        return reason
    versions = _versions(session, project, document, embedder.model)
    done, total = sum(item.embedded for item in versions), sum(item.chunks for item in versions)
    progress(done, total)
    for version in versions:
        for start in range(version.embedded, version.chunks, BATCH):
            rows = session.execute(text(
                "SELECT id, normalized_text FROM corpus_chunks WHERE document_version_id = :v "
                "ORDER BY chunk_order, id OFFSET :o LIMIT :n"),
                {"v": version.canonical, "o": start, "n": BATCH}).all()
            session.commit()  # no transaction stays open while the model computes
            try:
                vectors = embedder.embed([row[1] for row in rows]) if rows else []
            except ToolError as exc:
                return exc.code
            if rows:
                _store(session, version, embedder.model, start, [row[0] for row in rows], vectors)
            done += len(rows)
            progress(done, total)
    return None
