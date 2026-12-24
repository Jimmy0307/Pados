# SPDX-License-Identifier: AGPL-3.0-only
"""A knowledge service on the disposable test database, with a small deterministic embedder instead of a model."""
from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator, Collection, Sequence
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from pados.config import get_settings
from pados.enterprise.classification import DataClassification
from pados.project_knowledge import references
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.service import ImportRequest, KnowledgeService
from pados.project_knowledge.terms import tokens


class WordEmbedder:
    """Hashed word counts: equal words give equal directions. ``reason`` simulates a missing model."""

    model, minimum_similarity = "test-words", 0.0

    def __init__(self, reason: str | None = None) -> None:
        self.reason, self.texts = reason, 0

    def unavailable(self) -> str | None:
        return self.reason

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        self.texts += len(texts)
        vectors = []
        for value in texts:
            vector = [0.01] * 64
            for token in tokens(value):
                vector[hashlib.sha256(token.encode()).digest()[0] % 64] += 1.0
            vectors.append(tuple(vector))
        return vectors

    def embed_query(self, text: str) -> tuple[float, ...]:
        return self.embed([text])[0]


class DatabaseProjects:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self.left: int | None = None

    def storage_left(self, _project: UUID) -> int | None:
        return self.left

    def mentioned(self, project: UUID, names: Collection[str]) -> set[str]:
        with Session(self._engine) as session:
            return references.mentioned(session, project, names).found

    def level(self, project: UUID) -> DataClassification:
        with self._engine.connect() as connection:
            row = connection.execute(text("SELECT classification FROM projects WHERE id = :p"), {"p": project}).first()
        if row is None:
            raise KnowledgeError("KNOWLEDGE_PROJECT_NOT_FOUND")
        return DataClassification(row[0].upper())

    def project_into_corpus(self, project: UUID) -> None:
        self.level(project)


def new_project(engine: Engine, level: str = "INTERNAL") -> str:
    identity = str(uuid4())
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO projects(id, name, root_path, classification) "
                                "VALUES (CAST(:i AS uuid), :n, :r, :c)"),
                           {"i": identity, "n": f"knowledge-{identity}", "r": f"/synthetic/{identity}", "c": level})
    return identity


def service(engine: Engine, folder: Path, embedder: WordEmbedder | None = None, **settings: Any) -> KnowledgeService:
    return KnowledgeService(get_settings().model_copy(update=settings), projects=DatabaseProjects(engine),
                            engine=engine, embedder=embedder or WordEmbedder(), staging_folder=folder,
                            sleep=lambda _: None)


async def _blocks(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), 65536):
        yield data[start:start + 65536]


def start(knowledge: KnowledgeService, project: str, name: str, content: str | bytes, **options: Any) -> dict[str, Any]:
    data = content.encode() if isinstance(content, str) else content
    return asyncio.run(knowledge.start_import(project, ImportRequest(name, "tester", **options), _blocks(data)))


def add(knowledge: KnowledgeService, project: str, name: str, content: str | bytes, **options: Any) -> dict[str, Any]:
    """Import and wait. Returns the finished job."""
    job = start(knowledge, project, name, content, **options)
    knowledge.close()
    return knowledge.job(project, job["id"])
