# SPDX-License-Identifier: AGPL-3.0-only
"""What keeps a collection of documents usable over the years, next to importing and searching it (``service``).

Folders chosen again, original files, review dates, old versions, and documents that belong to no project yet. Like the
service, every call names the project, and nothing here decides who may call it: the routes do.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.orm import Session

from pados.enterprise.classification import DataClassification
from pados.project_knowledge import documents, folders, originals, unlinked, versions
from pados.project_knowledge.availability import ProjectAuthority
from pados.project_knowledge.errors import KnowledgeError

Project = Callable[[str], tuple[UUID, DataClassification]]


class Library:
    def __init__(self, session: Callable[[], AbstractContextManager[Session]], project: Project,
                 projects: ProjectAuthority) -> None:
        self._session, self._project, self._projects = session, project, projects

    @contextmanager
    def _scope(self, project_id: str) -> Iterator[tuple[Session, UUID]]:
        project, _ = self._project(project_id)
        with self._session() as session:
            yield session, project

    # -- a folder chosen again -------------------------------------------------------------------------------------------
    def plan_folder(self, project_id: str, folder: str, files: Sequence[folders.ListedFile]) -> dict[str, Any]:
        project, floor = self._project(project_id)
        with self._session() as session:
            return folders.plan(session, project, floor, folder, files)

    def link_folder(self, project_id: str, folder: str, files: Sequence[folders.ListedFile]) -> int:
        with self._scope(project_id) as (session, project):
            return folders.link_known(session, project, folder, files)

    # -- original files --------------------------------------------------------------------------------------------------
    def originals(self, project_id: str) -> dict[str, Any]:
        with self._scope(project_id) as (session, project):
            return originals.state(session, project, self.originals_limit(project))

    def originals_limit(self, project: UUID) -> int:
        """What the storage budget of the project leaves for its original files, or the default without a budget."""
        try:
            left = self._projects.storage_left(project)
        except (OperationalError, InterfaceError):
            raise KnowledgeError("KNOWLEDGE_UNAVAILABLE") from None
        return originals.DEFAULT_LIMIT if left is None else max(left, 0)

    def room_for_originals(self, project: UUID) -> int:
        """Asked before each import: nothing is measured for a project that keeps no files."""
        with self._session() as session:
            wanted = originals.wanted(session, project)
        return self.originals_limit(project) if wanted else 0

    def keep_originals(self, project_id: str, keep: bool, *, actor: str) -> dict[str, Any]:
        project, _ = self._project(project_id)
        self._projects.project_into_corpus(project)
        with self._session() as session:
            originals.choose(session, project, keep, actor=actor)
        return self.originals(project_id)

    def original(self, project_id: str, document_id: str, version: int) -> tuple[str, str, str, bytes]:
        with self._scope(project_id) as (session, project):
            return originals.read(session, project, documents.uuid_or_missing(document_id), version)

    def delete_originals(self, project_id: str) -> dict[str, int]:
        with self._scope(project_id) as (session, project):
            return originals.delete_all(session, project)

    def original_bytes(self) -> dict[str, int]:
        """project id -> bytes, for the storage page of the whole installation."""
        with self._session() as session:
            return {str(project): size for project, (_, size) in originals.usage(session).items()}

    # -- freshness and old versions ----------------------------------------------------------------------------------------
    def set_review(self, project_id: str, document_id: str, review_on: date | None, *, actor: str) -> None:
        with self._scope(project_id) as (session, project):
            documents.set_review(session, project, documents.uuid_or_missing(document_id), review_on, actor=actor)

    def _mentions(self, project: UUID) -> versions.Mentions:
        def look(names: Collection[str]) -> set[str]:
            try:
                return self._projects.mentioned(project, names)
            except (OperationalError, InterfaceError):  # the other database did not answer: nothing is known, nothing goes
                raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN") from None

        return look

    def old_versions(self, project_id: str, rule: versions.OldVersions) -> dict[str, Any]:
        with self._scope(project_id) as (session, project):
            return versions.preview(session, project, rule, self._mentions(project))

    def remove_old_versions(self, project_id: str, rule: versions.OldVersions, *, confirmation: str,
                            actor: str) -> dict[str, int]:
        with self._scope(project_id) as (session, project):
            return versions.remove(session, project, rule, self._mentions(project), confirmation=confirmation, actor=actor)

    # -- documents without a project -----------------------------------------------------------------------------------------
    def unlinked(self) -> dict[str, Any]:
        with self._session() as session:
            return unlinked.list_unlinked(session)

    def link(self, project_id: str, document_id: str, level: DataClassification, *, actor: str) -> str:
        project, floor = self._project(project_id)
        self._projects.project_into_corpus(project)
        with self._session() as session:
            return str(unlinked.link(session, project, documents.uuid_or_missing(document_id), level, floor=floor,
                                     actor=actor))
