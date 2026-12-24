# SPDX-License-Identifier: AGPL-3.0-only
"""Words inside documents and memory records, over one project or all of them.

This module ranks nothing itself. Passages come from the project knowledge search and memories from the memory page's own
search; each project is asked for itself, with the classification ceiling the person chose, so a document or a project
above the ceiling gives no text: it is only counted. The time is bounded, and projects that were not reached are named.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from sqlalchemy.orm import Session

from pados.enterprise.classification import DataClassification
from pados.execution.context import redact
from pados.memory_desk import meaning, reads
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.indexing import Embedder
from pados.work_management.common import WorkRefused, rows
from pados.work_management.links import level_of
from pados.work_management.search import words_of

EACH_PROJECT, PROJECTS_MAX, TEXT_MAX = 5, 40, 300
SECONDS: Final = 8.0  # under the read deadline of the page

Sessions = Callable[[], AbstractContextManager[Session]]
Project = Mapping[str, Any]


class PassageSearch(Protocol):
    def search(self, project_id: str, query: str, *, ceiling: DataClassification, limit: int) -> dict[str, Any]: ...


@dataclass(frozen=True)
class _Asked:
    """The question as the local model reads it, made once and before a transaction is open."""

    embedder: Embedder | None
    memories: meaning.Meaning | None


@dataclass
class _Answer:
    documents: list[tuple[float, dict[str, Any]]] = field(default_factory=list)
    memories: list[dict[str, Any]] = field(default_factory=list)
    withheld_documents: int = 0
    withheld_projects: int = 0
    not_reached: list[str] = field(default_factory=list)
    more: list[str] = field(default_factory=list)
    problem: str | None = None
    read_memories: int = 0  # by the model, in the projects that were looked at
    all_memories: int = 0


def _projects(session: Session, project_id: str | None) -> list[dict[str, Any]]:
    found = rows(session, "SELECT id::text AS id, name, status, classification FROM projects "
                 "WHERE CAST(:id AS uuid) IS NULL OR id = CAST(:id AS uuid) ORDER BY (status = 'archived'), name, id",
                 {"id": project_id})
    if project_id is not None and not found:
        raise WorkRefused("PROJECT_NOT_FOUND", 404)
    return found


def _of(project: Project) -> dict[str, Any]:
    return {"project_id": project["id"], "project_name": project["name"], "project_archived": project["status"] == "archived"}


def _short(value: object) -> str:
    text = redact(str(value))
    return text if len(text) <= TEXT_MAX else text[:TEXT_MAX] + "…"


def _passages(knowledge: PassageSearch, project: Project, query: str, ceiling: DataClassification, into: _Answer) -> None:
    found = knowledge.search(str(project["id"]), query, ceiling=ceiling, limit=EACH_PROJECT)
    into.withheld_documents += int(found["withheld_documents"])
    if len(found["results"]) >= EACH_PROJECT:
        into.more.append(str(project["name"]))
    into.documents += [(float(hit["score"]), {
        **_of(project), "id": hit["evidence_id"], "document_id": hit["document_id"], "title": redact(str(hit["title"])),
        "text": _short(hit["quote"]), "place": hit["anchor_label"], "version": hit["version"],
        "classification": hit["classification"], "by": "WORDS" if hit["keyword_score"] else "MEANING"})
        for hit in found["results"]]


def _memories(sessions: Sessions, project: Project, query: str, asked: _Asked, into: _Answer) -> None:
    with sessions() as session:
        found = reads.list_memories(session, str(project["id"]), reads.Filter(query=query, limit=EACH_PROJECT), asked.memories)
        state = meaning.state(session, str(project["id"]), asked.embedder, asked.memories)
    into.read_memories += int(state["indexed"])
    into.all_memories += int(state["total"])
    if found["total"] > EACH_PROJECT and project["name"] not in into.more:
        into.more.append(str(project["name"]))
    into.memories += [{**_of(project), "id": row["id"], "title": row["title"], "text": _short(row["text"]),
                       "state": row["state"], "freshness": row["freshness"], "by": row["by"],
                       "classification": level_of(project["classification"]).value} for row in found["memories"]]


def _look(sessions: Sessions, knowledge: PassageSearch | None, projects: list[dict[str, Any]], query: str,
          ceiling: DataClassification, asked: _Asked) -> _Answer:
    answer = _Answer(problem=None if knowledge is not None else "KNOWLEDGE_NOT_CONFIGURED")
    until = time.monotonic() + SECONDS
    for number, project in enumerate(projects):
        if level_of(project["classification"]).rank > ceiling.rank:
            answer.withheld_projects += 1  # neither its documents nor its memories are looked at, and its name is not given
            continue
        if number >= PROJECTS_MAX or time.monotonic() > until:
            answer.not_reached.append(str(project["name"]))
            continue
        _memories(sessions, project, query, asked, answer)
        if knowledge is None or answer.problem is not None:
            continue
        try:
            _passages(knowledge, project, query, ceiling, answer)
        except KnowledgeError as exc:
            answer.problem = exc.code  # the same for every project: the database, or words that say nothing
    return answer


def search_text(sessions: Sessions, knowledge: PassageSearch | None, query: str, project_id: str | None,
                ceiling: DataClassification) -> dict[str, Any]:
    asked = " ".join(words_of(query))
    with sessions() as session:
        projects = _projects(session, project_id)
    embedder: Embedder | None = getattr(knowledge, "embedder", None)
    by_meaning = meaning.ask(embedder, asked)
    found = _look(sessions, knowledge, projects, asked, ceiling, _Asked(embedder, by_meaning))
    reason = by_meaning.reason if by_meaning else meaning.NO_KNOWLEDGE
    ranked = sorted(found.documents, key=lambda item: -item[0])  # equal scores stay in the order of the projects
    return {"projection": "pados.work.text-search.v1", "authority": "PROJECTION_ONLY", "query": asked, "ceiling": ceiling.value,
            "documents": [hit for _, hit in ranked], "memories": found.memories,
            "memory_search": {"mode": "HYBRID" if reason is None and found.read_memories else "KEYWORD", "reason": reason,
                              "indexed": found.read_memories, "total": found.all_memories},
            "withheld": {"documents": found.withheld_documents, "projects": found.withheld_projects},
            "more": found.more, "not_reached": found.not_reached,
            "unavailable": {"documents": found.problem} if found.problem else {}}
