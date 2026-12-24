# SPDX-License-Identifier: AGPL-3.0-only
"""The knowledge routes for keeping a collection: folders, original files, review dates, old versions, unlinked documents.

SESSION SCOPES (as enforced by ``src/pados/identity/scopes.py``; least privilege):
  GET originals, versions/cleanup, documents/{id}/versions/{n}/original -> allowed: this project's own documents
  POST folder/plan, folder/links                 -> allowed: compares digests; connects a file to its own document
  POST documents/{id}/review                     -> allowed: a date, like the other details of a document
  POST originals                                 -> control token only: decides whether whole files are stored
  POST originals/delete, versions/cleanup        -> control token only: delete stored content
  GET /control/knowledge/unlinked, POST unlinked/{id}/link -> control token only: outside every project until now
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from pados.enterprise.classification import DataClassification
from pados.file_response import file_response
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.folders import MAX_FILES, ListedFile
from pados.project_knowledge.http import BASE, actor_of, run
from pados.project_knowledge.service import KnowledgeService
from pados.project_knowledge.versions import MAX_AGE_DAYS, MAX_KEEP, OldVersions


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FolderFile(_Body):
    path: str = Field(min_length=1, max_length=1000)  # a longer or odd name is refused for itself, not for the folder
    size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class FolderListing(_Body):
    folder: str = Field(min_length=1, max_length=400)
    files: list[FolderFile] = Field(min_length=1, max_length=MAX_FILES)

    def listed(self) -> list[ListedFile]:
        return [ListedFile(item.path, item.size, item.sha256) for item in self.files]


class KeepOriginals(_Body):
    keep: bool


class Confirmed(_Body):
    confirm: bool

    def check(self) -> None:
        if not self.confirm:
            raise KnowledgeError("KNOWLEDGE_CONFIRMATION_REQUIRED")


class CleanupConfirmation(Confirmed):
    keep: int = Field(ge=1, le=MAX_KEEP)
    older_than_days: int = Field(ge=0, le=MAX_AGE_DAYS)
    confirmation: str = Field(min_length=64, max_length=64)


class ReviewDate(_Body):
    review_on: date | None


class LinkDocument(_Body):
    classification: DataClassification


def register_library_routes(app: FastAPI, knowledge: KnowledgeService, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]
    _register_folders(app, knowledge, ControlAuth)
    _register_originals(app, knowledge, ControlAuth)
    _register_upkeep(app, knowledge, ControlAuth)
    _register_unlinked(app, knowledge, ControlAuth)


def _register_folders(app: FastAPI, knowledge: KnowledgeService, ControlAuth: Any) -> None:  # noqa: N803
    @app.post(BASE + "/folder/plan")
    def knowledge_folder_plan(project_id: str, payload: FolderListing, _: ControlAuth) -> object:
        return {"status": "ok", "plan": run(lambda: knowledge.library.plan_folder(project_id, payload.folder,
                                                                                  payload.listed()))}

    @app.post(BASE + "/folder/links")
    def knowledge_folder_links(project_id: str, payload: FolderListing, _: ControlAuth) -> object:
        return {"status": "ok", "linked": run(lambda: knowledge.library.link_folder(project_id, payload.folder,
                                                                                    payload.listed()))}


def _register_originals(app: FastAPI, knowledge: KnowledgeService, ControlAuth: Any) -> None:  # noqa: N803
    @app.get(BASE + "/originals")
    def knowledge_originals(project_id: str, _: ControlAuth) -> object:
        return {"status": "ok", "originals": run(lambda: knowledge.library.originals(project_id))}

    @app.post(BASE + "/originals")
    def knowledge_originals_choice(project_id: str, payload: KeepOriginals, request: Request, _: ControlAuth) -> object:
        return {"status": "ok", "originals": run(lambda: knowledge.library.keep_originals(
            project_id, payload.keep, actor=actor_of(request)))}

    @app.post(BASE + "/originals/delete")
    def knowledge_originals_delete(project_id: str, payload: Confirmed, _: ControlAuth) -> object:
        def delete() -> dict[str, int]:
            payload.check()
            return knowledge.library.delete_originals(project_id)

        return {"status": "ok", "deleted": run(delete)}

    @app.get(BASE + "/documents/{document_id}/versions/{version}/original")
    def knowledge_original(project_id: str, document_id: str, version: int, _: ControlAuth) -> object:
        name, media_type, digest, data = run(lambda: knowledge.library.original(project_id, document_id, version))
        return file_response(name, media_type, digest, data)


def _register_upkeep(app: FastAPI, knowledge: KnowledgeService, ControlAuth: Any) -> None:  # noqa: N803
    @app.post(BASE + "/documents/{document_id}/review")
    def knowledge_review(project_id: str, document_id: str, payload: ReviewDate, request: Request,
                         _: ControlAuth) -> object:
        def review() -> dict[str, Any]:
            knowledge.library.set_review(project_id, document_id, payload.review_on, actor=actor_of(request))
            return knowledge.document(project_id, document_id)

        return {"status": "ok", "document": run(review)}

    @app.get(BASE + "/versions/cleanup")
    def knowledge_old_versions(project_id: str, _: ControlAuth, keep: Annotated[int, Query(ge=1, le=MAX_KEEP)] = 1,
                               older_than_days: Annotated[int, Query(ge=0, le=MAX_AGE_DAYS)] = 0) -> object:
        return {"status": "ok", "preview": run(lambda: knowledge.library.old_versions(
            project_id, OldVersions(keep, older_than_days)))}

    @app.post(BASE + "/versions/cleanup")
    def knowledge_old_versions_remove(project_id: str, payload: CleanupConfirmation, request: Request,
                                      _: ControlAuth) -> object:
        def remove() -> dict[str, int]:
            payload.check()
            return knowledge.library.remove_old_versions(
                project_id, OldVersions(payload.keep, payload.older_than_days), confirmation=payload.confirmation,
                actor=actor_of(request))

        return {"status": "ok", "removed": run(remove)}


def _register_unlinked(app: FastAPI, knowledge: KnowledgeService, ControlAuth: Any) -> None:  # noqa: N803
    @app.get("/control/knowledge/unlinked")
    def knowledge_unlinked(_: ControlAuth) -> object:
        return {"status": "ok", **run(knowledge.library.unlinked)}

    @app.post(BASE + "/unlinked/{document_id}/link")
    def knowledge_link(project_id: str, document_id: UUID, payload: LinkDocument, request: Request,
                       _: ControlAuth) -> object:
        return {"status": "ok", "document_id": run(lambda: knowledge.library.link(
            project_id, str(document_id), payload.classification, actor=actor_of(request)))}
