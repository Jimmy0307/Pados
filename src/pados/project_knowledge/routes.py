# SPDX-License-Identifier: AGPL-3.0-only
"""``/control/projects/{project_id}/knowledge``: documents, imports, search, evidence and relationships of one project.

The project is always part of the path, so there is no route that could answer without an asking project.

SESSION SCOPES (as enforced by ``src/pados/identity/scopes.py``; least privilege):
  every GET                                          -> allowed for sessions (read only, this project only)
  POST imports, jobs/{id}/retry|cancel, reindex      -> allowed: adds the person's own file, like project documents
  POST documents/{id}/metadata, search               -> allowed: title, tags, notes, archive; a ranked read
  POST relationships, .../proposals|confirm|reject   -> allowed: a person's statement, or a decision on a proposal
  POST documents/{id}/classification                 -> control token only (it can lower a level)
  POST documents/{id}/remove                         -> control token only (deletes stored content)
  POST relationships/{id}/delete                     -> control token only (deletes a record and its author)
"""
# No ``from __future__ import annotations``: FastAPI must see the route annotations built from the local
# ``control_auth`` dependency at definition time.
from collections.abc import Callable
from typing import Annotated, Any, TypeVar
from uuid import UUID

from fastapi import FastAPI, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from pados.config import Settings
from pados.control.security import CONTROL_TOKEN_HEADER
from pados.enterprise.classification import DataClassification
from pados.operability.errors import (
    NEVER_RETRYABLE,
    ErrorCategory,
    PadosError,
    WriteOutcome,
    category_for_status,
)
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.relationships import NewRelationship, RelationshipType
from pados.project_knowledge.service import ImportRequest, KnowledgeService

T = TypeVar("T")
BASE = "/control/projects/{project_id}/knowledge"
_MESSAGE = "The knowledge request was not completed. The code names the reason."


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MetadataUpdate(_Body):
    """The whole editable set (replace semantics); an empty title goes back to the imported one."""

    title: str | None = Field(default=None, max_length=500)
    tags: list[str] = Field(default_factory=list, max_length=40)
    notes: str = Field(default="", max_length=10_000)
    archived: bool = False


class ClassificationChange(_Body):
    classification: DataClassification


class RemovalConfirmation(_Body):
    confirm: bool
    confirmation: str = Field(min_length=64, max_length=64)


class SearchRequest(_Body):
    query: str = Field(min_length=1, max_length=500)
    max_classification: DataClassification = DataClassification.RESTRICTED
    limit: int = Field(default=10, ge=1, le=50)


class RelationshipCreate(_Body):
    left_document_id: UUID
    right_document_id: UUID
    type: RelationshipType
    evidence_ids: list[UUID] = Field(default_factory=list, max_length=20)
    note: str = Field(default="", max_length=2000)


class ReindexRequest(_Body):
    document_id: UUID | None = None


def _declared(error: KnowledgeError) -> PadosError:
    category = category_for_status(error.status)
    if error.status >= 500:
        category = ErrorCategory.DEPENDENCY if error.status == 503 else ErrorCategory.INTERNAL
    return PadosError(error.code, category, message=_MESSAGE, status_code=error.status,
                      retryable=error.retryable and category not in NEVER_RETRYABLE, write_occurred=WriteOutcome.NO,
                      details={"document_id": error.document_id} if error.document_id else None)


def run(call: Callable[[], T]) -> T:
    try:
        return call()
    except KnowledgeError as exc:
        raise _declared(exc) from None


def _by_token(request: Request) -> bool:
    """``control_auth`` already verified the header when it is present, and refused the request otherwise."""
    return CONTROL_TOKEN_HEADER in request.headers


def _actor(request: Request) -> str:
    return "operator:control-token" if _by_token(request) else "operator:session"


def register_knowledge_routes(app: FastAPI, settings: Settings, *, control_auth: Any,
                              service: KnowledgeService | None = None) -> KnowledgeService:
    knowledge = app.state.pados_knowledge = service or KnowledgeService(settings)  # knowledge_lifespan stops it
    ControlAuth = Annotated[None, control_auth]
    _register_reads(app, knowledge, ControlAuth)
    _register_documents(app, knowledge, ControlAuth)
    _register_jobs(app, knowledge, ControlAuth)
    _register_relationships(app, knowledge, ControlAuth)
    return knowledge


def _register_reads(app: FastAPI, knowledge: KnowledgeService, ControlAuth: Any) -> None:  # noqa: N803
    @app.get(BASE)
    def knowledge_status(project_id: str, _: ControlAuth) -> object:
        return {"status": "ok", "knowledge": run(lambda: knowledge.status(project_id))}

    @app.get(BASE + "/documents")
    def knowledge_documents(project_id: str, _: ControlAuth, archived: bool = False,
                            limit: Annotated[int, Query(ge=1, le=100)] = 50,
                            offset: Annotated[int, Query(ge=0, le=100_000)] = 0) -> object:
        return {"status": "ok", **run(lambda: knowledge.list_documents(project_id, archived=archived, limit=limit,
                                                                       offset=offset))}

    @app.get(BASE + "/documents/{document_id}")
    def knowledge_document(project_id: str, document_id: str, _: ControlAuth) -> object:
        return {"status": "ok", "document": run(lambda: knowledge.document(project_id, document_id))}

    @app.get(BASE + "/documents/{document_id}/units/{number}")
    def knowledge_unit(project_id: str, document_id: str, number: int, _: ControlAuth,
                       version: Annotated[int, Query(ge=1)] = 1) -> object:
        return {"status": "ok", "unit": run(lambda: knowledge.unit(project_id, document_id, version, number))}

    @app.get(BASE + "/documents/{document_id}/removal-preview")
    def knowledge_removal_preview(project_id: str, document_id: str, _: ControlAuth) -> object:
        return {"status": "ok", "preview": run(lambda: knowledge.removal_preview(project_id, document_id))}

    @app.get(BASE + "/evidence/{evidence_id}")
    def knowledge_evidence(project_id: str, evidence_id: str, _: ControlAuth) -> object:
        return {"status": "ok", "evidence": run(lambda: knowledge.evidence(project_id, evidence_id))}

    @app.post(BASE + "/search")
    def knowledge_search(project_id: str, payload: SearchRequest, _: ControlAuth) -> object:
        return {"status": "ok", **run(lambda: knowledge.search(
            project_id, payload.query, ceiling=payload.max_classification, limit=payload.limit))}


def _register_documents(app: FastAPI, knowledge: KnowledgeService, ControlAuth: Any) -> None:  # noqa: N803
    @app.post(BASE + "/documents/{document_id}/metadata")
    def knowledge_metadata(project_id: str, document_id: str, payload: MetadataUpdate, request: Request,
                           _: ControlAuth) -> object:
        return {"status": "ok", "document": run(lambda: knowledge.update_metadata(
            project_id, document_id, title=payload.title, tags=payload.tags, notes=payload.notes,
            archived=payload.archived, actor=_actor(request)))}

    @app.post(BASE + "/documents/{document_id}/classification")
    def knowledge_classification(project_id: str, document_id: str, payload: ClassificationChange, request: Request,
                                 _: ControlAuth) -> object:
        return {"status": "ok", "document": run(lambda: knowledge.classify(
            project_id, document_id, payload.classification, actor=_actor(request), may_lower=_by_token(request)))}

    @app.post(BASE + "/documents/{document_id}/remove")
    def knowledge_remove(project_id: str, document_id: str, payload: RemovalConfirmation, request: Request,
                         _: ControlAuth) -> object:
        def remove() -> dict[str, Any]:
            if not payload.confirm:
                raise KnowledgeError("KNOWLEDGE_CONFIRMATION_REQUIRED")
            return knowledge.remove(project_id, document_id, confirmation=payload.confirmation, actor=_actor(request))

        return {"status": "ok", "removal": run(remove)}


def _register_jobs(app: FastAPI, knowledge: KnowledgeService, ControlAuth: Any) -> None:  # noqa: N803
    @app.get(BASE + "/jobs")
    def knowledge_jobs(project_id: str, _: ControlAuth) -> object:
        return {"status": "ok", "jobs": run(lambda: knowledge.jobs(project_id))}

    @app.get(BASE + "/jobs/{job_id}")
    def knowledge_job(project_id: str, job_id: str, _: ControlAuth) -> object:
        return {"status": "ok", "job": run(lambda: knowledge.job(project_id, job_id))}

    @app.post(BASE + "/imports", status_code=202)
    async def knowledge_import(project_id: str, request: Request, _: ControlAuth,
                               file_name: Annotated[str, Query(min_length=1, max_length=400)],
                               title: Annotated[str | None, Query(max_length=500)] = None,
                               classification: DataClassification | None = None,
                               document_id: str | None = None) -> object:
        """The body is the file itself, streamed: a multipart form would first be collected by the framework."""
        try:
            job = await knowledge.start_import(project_id, ImportRequest(
                file_name, _actor(request), title=title, classification=classification, target=document_id),
                request.stream())
        except KnowledgeError as exc:
            raise _declared(exc) from None
        return {"status": "ok", "job": job}

    @app.post(BASE + "/jobs/{job_id}/retry", status_code=202)
    def knowledge_job_retry(project_id: str, job_id: str, _: ControlAuth) -> object:
        return {"status": "ok", "job": run(lambda: knowledge.retry(project_id, job_id))}

    @app.post(BASE + "/jobs/{job_id}/cancel")
    def knowledge_job_cancel(project_id: str, job_id: str, _: ControlAuth) -> object:
        return {"status": "ok", "job": run(lambda: knowledge.cancel(project_id, job_id))}

    @app.post(BASE + "/reindex", status_code=202)
    def knowledge_reindex(project_id: str, payload: ReindexRequest, request: Request, _: ControlAuth) -> object:
        document = str(payload.document_id) if payload.document_id else None
        return {"status": "ok", "job": run(lambda: knowledge.reindex(project_id, document, actor=_actor(request)))}


def _register_relationships(app: FastAPI, knowledge: KnowledgeService, ControlAuth: Any) -> None:  # noqa: N803
    @app.get(BASE + "/relationships")
    def knowledge_relationships(project_id: str, _: ControlAuth, document_id: str | None = None) -> object:
        return {"status": "ok", "relationships": run(lambda: knowledge.relationships(project_id, document_id))}

    @app.post(BASE + "/relationships", status_code=201)
    def knowledge_relate(project_id: str, payload: RelationshipCreate, request: Request, _: ControlAuth) -> object:
        item = NewRelationship(payload.left_document_id, payload.right_document_id, payload.type,
                               tuple(payload.evidence_ids), payload.note)
        return {"status": "ok", "relationship": run(lambda: knowledge.relate(project_id, item, actor=_actor(request)))}

    @app.post(BASE + "/relationships/proposals")
    def knowledge_propose(project_id: str, request: Request, _: ControlAuth) -> object:
        return {"status": "ok", "created": run(lambda: knowledge.propose_relationships(
            project_id, actor=_actor(request)))}

    def decide(project_id: str, relationship_id: str, request: Request, confirm: bool) -> object:
        return {"status": "ok", "relationship": run(lambda: knowledge.decide_relationship(
            project_id, relationship_id, confirm=confirm, actor=_actor(request)))}

    @app.post(BASE + "/relationships/{relationship_id}/confirm")
    def knowledge_relationship_confirm(project_id: str, relationship_id: str, request: Request,
                                       _: ControlAuth) -> object:
        return decide(project_id, relationship_id, request, True)

    @app.post(BASE + "/relationships/{relationship_id}/reject")
    def knowledge_relationship_reject(project_id: str, relationship_id: str, request: Request,
                                      _: ControlAuth) -> object:
        return decide(project_id, relationship_id, request, False)

    @app.post(BASE + "/relationships/{relationship_id}/delete")
    def knowledge_relationship_delete(project_id: str, relationship_id: str, _: ControlAuth) -> object:
        run(lambda: knowledge.delete_relationship(project_id, relationship_id))
        return {"status": "ok"}
