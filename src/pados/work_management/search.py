# SPDX-License-Identifier: AGPL-3.0-only
"""One search over the names of projects, goals, tasks, documents, results and memory records.

Every word has to be part of the name. This is a plain comparison of characters, so it works for Chinese without a word
list. Only names are searched and shown, never the content of a document or a memory record. With ``project_id`` nothing
of another project is looked at. An area that can not be read (the knowledge database is off) is named in
``unavailable``; the others still answer.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

from sqlalchemy.orm import Session

from pados.control import project_documents
from pados.control.product_errors import ProductControlError
from pados.execution.context import redact
from pados.project_knowledge.errors import KnowledgeError
from pados.work_management.common import WorkRefused, load_goal, rows

QUERY_MAX, WORDS_MAX, EACH_MAX, FILE_PROJECTS_MAX = 100, 8, 20, 50


class DocumentTitles(Protocol):
    def find_titles(self, project_ids: list[str], patterns: list[str], limit: int) -> list[dict[str, Any]]: ...


def words_of(query: str) -> list[str]:
    cleaned = unicodedata.normalize("NFC", query).strip()  # not NFKC: names keep their full-width characters
    if not cleaned or len(cleaned) > QUERY_MAX or any(unicodedata.category(ch) == "Cc" for ch in cleaned):
        raise WorkRefused("SEARCH_QUERY_INVALID", 422)
    return cleaned.split()[:WORDS_MAX]


def patterns_of(words: Sequence[str]) -> list[str]:
    """``ILIKE`` patterns; the characters with a meaning there are taken literally."""
    escaped = (word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for word in words)
    return [f"%{word}%" for word in escaped]


# kind -> (columns and tables, the searched name, what is left out, order)
_SOURCES: Final[Mapping[str, tuple[str, str, str, str]]] = {
    "goals": ("SELECT g.id::text AS id, g.project_id::text AS project_id, g.objective AS title, g.status FROM project_goals g",
              "g.objective", "g.status <> 'SUPERSEDED' AND g.project_id", "g.created_at DESC, g.id"),
    "tasks": ("SELECT t.id::text AS id, t.project_id::text AS project_id, t.project_goal_id::text AS goal_id, t.title, "
              "CASE WHEN t.archived_at IS NULL THEN 'ACTIVE' ELSE 'ARCHIVED' END AS status FROM project_task_drafts t",
              "t.title", "t.project_id", "(t.archived_at IS NOT NULL), t.updated_at DESC, t.id"),
    "results": ("SELECT c.candidate_id::text AS id, c.project_id::text AS project_id, c.loop_id::text AS loop_id, "
                "g.objective AS title, COALESCE(d.decision, c.verification_status) AS status "
                "FROM result_acceptance_candidates c JOIN task_loops l ON l.id = c.loop_id "
                "JOIN task_goals g ON g.id = l.task_goal_id "
                "LEFT JOIN result_acceptance_decisions d ON d.candidate_id = c.candidate_id",
                "g.objective", "c.project_id", "c.created_at DESC, c.candidate_id"),
    "memory": ("SELECT m.id::text AS id, m.project_id::text AS project_id, m.title, m.verification_status AS status "
               "FROM memory_records m", "m.title", "m.project_id", "m.updated_at DESC, m.id"),
}


def _find(session: Session, kind: str, patterns: Sequence[str], projects: list[str]) -> list[dict[str, Any]]:
    select, name, scope, order = _SOURCES[kind]
    matches = "".join(f" AND {name} ILIKE :w{index}" for index in range(len(patterns)))
    return rows(session, f"{select} WHERE {scope} = ANY(CAST(:projects AS uuid[])){matches} ORDER BY {order} LIMIT :limit",
                {"projects": projects, "limit": EACH_MAX, **{f"w{index}": value for index, value in enumerate(patterns)}})


def _goals(session: Session, patterns: Sequence[str], projects: list[str]) -> list[dict[str, Any]]:
    """One entry for each goal, with its first id and its present text, also when an older draft matched."""
    found: dict[str, dict[str, Any]] = {}
    for row in _find(session, "goals", patterns, projects):
        goal = load_goal(session, row["project_id"], row["id"])
        found.setdefault(goal.root_id, {**row, "id": goal.root_id, "goal_id": goal.root_id,
                                        "title": goal.current["objective"], "status": goal.current["status"]})
    return list(found.values())


def _files(projects: Sequence[Mapping[str, Any]], words: Sequence[str], workspace: str) -> list[dict[str, Any]]:
    """Markdown documents in the project folders, by path."""
    wanted, found = [word.casefold() for word in words], []
    for project in projects[:FILE_PROJECTS_MAX]:
        try:
            root = project_documents.resolve_project_root(str(project["root_path"]), workspace)
        except ProductControlError:
            continue  # the folder is not on this computer now
        paths, _ = project_documents.markdown_paths(root)
        found += [{"id": path, "path": path, "project_id": project["id"], "title": path, "status": "FILE"}
                  for path in paths if all(word in path.casefold() for word in wanted)]
        if len(found) >= EACH_MAX:
            break
    return found[:EACH_MAX]


def _knowledge(knowledge: DocumentTitles | None, projects: list[str],
               patterns: list[str]) -> tuple[list[dict[str, Any]], str | None]:
    if knowledge is None:
        return [], "KNOWLEDGE_NOT_CONFIGURED"
    try:
        return knowledge.find_titles(projects, patterns, EACH_MAX), None
    except KnowledgeError as exc:
        return [], exc.code


@dataclass(frozen=True)
class Found:
    """What the operational database and the project folders gave; ``answer`` adds the knowledge database."""

    words: tuple[str, ...]
    projects: Mapping[str, Mapping[str, Any]]
    groups: Mapping[str, list[dict[str, Any]]]


def search_work(session: Session, query: str, project_id: str | None, *, workspace: str) -> Found:
    words = words_of(query)
    patterns = patterns_of(words)
    known = rows(session, "SELECT id::text AS id, name, status, root_path FROM projects "
                 "WHERE (CAST(:id AS uuid) IS NULL OR id = CAST(:id AS uuid)) ORDER BY (status = 'archived'), name, id",
                 {"id": project_id})
    if project_id is not None and not known:
        raise WorkRefused("PROJECT_NOT_FOUND", 404)
    ids, names = [str(row["id"]) for row in known], {str(row["id"]): row for row in known}
    named = [{"id": row["id"], "project_id": row["id"], "title": row["name"], "status": row["status"]} for row in known
             if all(word.casefold() in str(row["name"]).casefold() for word in words)][:EACH_MAX]
    groups = {"projects": named, "goals": _goals(session, patterns, ids),
              **{kind: _find(session, kind, patterns, ids) for kind in ("tasks", "results", "memory")},
              "files": _files(known, words, workspace)}
    return Found(words=tuple(words), projects=names, groups=groups)


def answer(found: Found, knowledge: DocumentTitles | None) -> dict[str, Any]:
    """The knowledge database is another one, so it is asked after the first session ended."""
    documents, problem = _knowledge(knowledge, list(found.projects), patterns_of(found.words))
    groups = {**found.groups, "documents": documents}
    return {"projection": "pados.work.search.v1", "authority": "PROJECTION_ONLY", "query": " ".join(found.words),
            "groups": {kind: [_shown(row, found.projects) for row in items] for kind, items in groups.items()},
            "more": [kind for kind, items in groups.items() if len(items) >= EACH_MAX],
            "unavailable": {"documents": problem} if problem else {}}


def _shown(row: Mapping[str, Any], names: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    project = names[str(row["project_id"])]
    return {**row, "title": redact(str(row["title"]))[:500], "project_name": project["name"],
            "project_archived": project["status"] == "archived"}
