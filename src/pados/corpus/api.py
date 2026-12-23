# SPDX-License-Identifier: AGPL-3.0-only
"""Typed local HTTP surface for P6.15 Corpus operator actions."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field

from pados.local_request import is_local_request
from pados.config import Settings
from pados.file_response import file_response

from . import operator, staged_files

# The id routes name no project in their path, so the asking project is a required query parameter: a batch, document,
# page or evidence id of another project answers exactly like one that does not exist.
ProjectScope = Annotated[str, Query(min_length=36, max_length=36)]


class BatchReviewRequest(BaseModel):
    selected_files: list[str] = Field(default_factory=list, max_length=100)


class BatchAuthorizationRequest(BaseModel):
    manifest_sha256: str = Field(min_length=64, max_length=64)
    selected_file_hashes: dict[str, str] = Field(min_length=1, max_length=100)
    expires_hours: int = Field(default=24, ge=1, le=168)
    ingest_after: bool = False


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=25, ge=1, le=100)


def _local_only(request: Request, settings: Settings) -> None:
    if not is_local_request(request):
        raise HTTPException(status_code=403, detail={"code": "LOCAL_ONLY", "message": "Corpus operator API is local-only"})
    if settings.api_host not in {"127.0.0.1", "localhost"}:
        raise HTTPException(status_code=503, detail={"code": "LOCAL_BINDING_REQUIRED", "message": "Corpus operator API requires localhost binding"})


def _call(function: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    return cast(dict[str, Any], _guarded(function, *args, **kwargs))


def _guarded(function: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return function(*args, **kwargs)
    except operator.OperatorError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, "write_occurred": exc.write_occurred},
        ) from exc


def register_corpus_routes(
    app: FastAPI,
    settings: Settings,
    *,
    content_auth: Any,
    include_project_routes: bool = True,
) -> None:
    """``content_auth`` is the control plane's dependency. It guards every route that can return document text or names:
    documents imported in the browser carry a classification, so being on this computer is not enough to read them."""
    content = [content_auth]

    def guard(request: Request) -> None:
        _local_only(request, settings)

    @app.get("/api/runtime", dependencies=content)
    def runtime_info(request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.runtime_info)

    if include_project_routes:
        @app.get("/api/projects", dependencies=content)
        def projects(request: Request) -> dict[str, Any]:
            guard(request)
            return _call(operator.list_projects)

        @app.get("/api/projects/{project_id}", dependencies=content)
        def project(project_id: str, request: Request) -> dict[str, Any]:
            guard(request)
            return _call(operator.get_project, project_id)

    @app.get("/api/projects/{project_id}/corpus/status", dependencies=content)
    def corpus_status(project_id: str, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.project_status, project_id)

    @app.post("/api/projects/{project_id}/corpus/batches", status_code=201, dependencies=content)
    async def create_batch(
        project_id: str,
        request: Request,
        files: Annotated[list[UploadFile], File(min_length=1, max_length=100)],
    ) -> dict[str, Any]:
        guard(request)
        uploads: list[operator.StagedUpload] = []
        for upload in files:
            content = await upload.read()
            uploads.append(operator.StagedUpload(upload.filename or "", upload.content_type or "", content))
        return _call(operator.stage_batch, project_id, uploads)

    @app.get("/api/projects/{project_id}/corpus/batches", dependencies=content)
    def project_batches(
        project_id: str,
        request: Request,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict[str, Any]:
        guard(request)
        return _call(operator.list_batches, project_id, page=page, page_size=page_size)

    @app.get("/api/corpus/batches/{batch_id}", dependencies=content)
    def batch(batch_id: str, project_id: ProjectScope, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.get_batch, project_id, batch_id)

    @app.get("/api/corpus/batches/{batch_id}/file", dependencies=content)
    def batch_file(batch_id: str, project_id: ProjectScope, request: Request,
                   path: Annotated[str, Query(min_length=1, max_length=400)]) -> Response:
        guard(request)
        name, sha256, data = _guarded(staged_files.staged_file, project_id, batch_id, path)
        return file_response(name, "application/pdf", sha256, data)

    @app.post("/api/corpus/batches/{batch_id}/scan", dependencies=content)
    def scan_batch(batch_id: str, project_id: ProjectScope, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.scan_batch, project_id, batch_id)

    @app.post("/api/corpus/batches/{batch_id}/review", dependencies=content)
    def review_batch(batch_id: str, project_id: ProjectScope, payload: BatchReviewRequest, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.review_batch, project_id, batch_id, payload.selected_files)

    @app.post("/api/corpus/batches/{batch_id}/authorize", dependencies=content)
    def authorize_batch(batch_id: str, project_id: ProjectScope, payload: BatchAuthorizationRequest, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(
            operator.authorize_batch,
            project_id,
            batch_id,
            manifest_sha256=payload.manifest_sha256,
            selected_file_hashes=payload.selected_file_hashes,
            expires_hours=payload.expires_hours,
            ingest_after=payload.ingest_after,
        )

    @app.post("/api/corpus/batches/{batch_id}/ingest", dependencies=content)
    def ingest_batch(batch_id: str, project_id: ProjectScope, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.ingest_batch, project_id, batch_id)

    @app.post("/api/corpus/batches/{batch_id}/retry", dependencies=content)
    def retry_batch(batch_id: str, project_id: ProjectScope, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.retry_batch, project_id, batch_id)

    @app.get("/api/projects/{project_id}/corpus/documents", dependencies=content)
    def documents(
        project_id: str,
        request: Request,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict[str, Any]:
        guard(request)
        return _call(operator.list_documents, project_id, page=page, page_size=page_size)

    @app.get("/api/corpus/documents/{document_id}", dependencies=content)
    def document(document_id: str, project_id: ProjectScope, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.get_document, project_id, document_id)

    @app.get("/api/corpus/documents/{document_id}/versions", dependencies=content)
    def document_versions(document_id: str, project_id: ProjectScope, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.get_document, project_id, document_id)

    @app.get("/api/corpus/documents/{document_id}/pages/{page_number}", dependencies=content)
    def document_page(document_id: str, page_number: int, project_id: ProjectScope, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.get_document_page, project_id, document_id, page_number)

    @app.post("/api/projects/{project_id}/corpus/search", dependencies=content)
    def corpus_search(project_id: str, payload: SearchRequest, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.search, project_id, payload.query, limit=payload.limit)

    @app.get("/api/corpus/evidence/{evidence_span_id}", dependencies=content)
    def evidence(evidence_span_id: str, project_id: ProjectScope, request: Request) -> dict[str, Any]:
        guard(request)
        return _call(operator.get_evidence, project_id, evidence_span_id)
