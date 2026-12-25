# SPDX-License-Identifier: AGPL-3.0-only
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import DataError, NoResultFound, SQLAlchemyError
from sqlalchemy.orm import Session

from pados import __version__
from pados.acceptance_keys.routes import mount_acceptance_keys
from pados.api.project_surfaces import register_project_surfaces
from pados.local_request import LoopbackHostGuard, is_local_request
from pados.compute_node.targets import refresh_devices
from pados.config import artifact_root, get_settings
from pados.control import projections
from pados.chat.routes import register_chat_routes
from pados.chat.service import ChatService
from pados.control.product_routes import register_product_control_routes
from pados.control import security as control_security
from pados.control import service as control_service
from pados.control import work_request_capture
from pados.control.schemas import (
    ApprovalCreate,
    ApprovalDecision,
    MessageCreate,
    ProjectionRenderRequest,
    WorkRequestCreate,
    WorkRequestRoute,
)
from pados.corpus import operator as corpus_operator
from pados.corpus.api import register_corpus_routes
from pados.corpus.operator_config import operational_settings
from pados.db import check_database, get_engine, session_scope
from pados.extensions.overview import register_extension_routes
from pados.external_integrations.routes import register_external_integration_routes
from pados.graph import register_graph_routes
from pados.identity import http as identity_http
from pados.identity import scopes as identity_scopes
from pados.identity.routes import mount_identity
from pados.logging_config import configure_logging, get_logger
from pados.loop import service as loop_service
from pados.loop import acceptance as loop_acceptance
from pados.loop import scope_authority
from pados.loop.schemas import LoopCreate, TaskGoalCreate, TaskPlanCreate
from pados.memory import packet as context_packet
from pados.memory import service as memory_service
from pados.memory.retrieval import RetrievalRequest, search_memory
from pados.operations.optional_health import LOAD_TIMEOUT_S, optional_configuration_checks, unanswered_checks
from pados.operations.control_routes import register_operations_control_routes
from pados.operations.routes import register_operations_routes
from pados.operations.service import system_health
from pados.product_loop.routes import register_product_loop_routes
from pados.operability import health as health_contract
from pados.operability.metrics import METRICS
from pados.operability.http import install_operability
from pados.providers.factory import chat_provider_mode
from pados.memory_desk.indexer import memory_index_lifespan
from pados.memory_desk.work import WorkMemories
from pados.project_knowledge.background import knowledge_lifespan
from pados.schedules.runner import schedules_lifespan
from pados.step_driver.background import step_driver_lifespan
from pados.step_driver.driver import StepDriver
from pados.step_driver.run_watch import cancel_run, pause_run, resume_run
from pados.project_knowledge.routes import register_knowledge_routes
from pados.providers.routes import register_provider_routes
from pados.runtime_plane.plan import ModelPlanner
from pados.runtime_plane.routes import register_runtime_plane_routes
from pados.remote.app import mount_remote
from pados.web import service as web_service
from pados.web.routes import register_web_routes
from pados.worker import registry as worker_registry
from pados.worker import service as worker_service


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    logger = get_logger("pados.api")
    from pados.compute_node.monitor import device_lifespan
    from pados.connectivity.runtime import connectivity_lifespan
    from pados.identity.audit_store import audit_lifespan
    from pados.worker.device_jobs import release_orphan

    # Background connectivity probe only when configured; unset starts nothing.
    memories = WorkMemories(lambda: session_scope(settings), lambda: app.state.pados_knowledge.embedder)
    driver = StepDriver(settings, lambda chosen: session_scope(chosen), step=memories.step)  # started by the lifespan
    app = FastAPI(title="Personal Autonomous Development OS", version=__version__,
                  lifespan=schedules_lifespan(settings, lambda chosen: session_scope(chosen), step_driver_lifespan(
                      driver, memory_index_lifespan(settings, lambda chosen: session_scope(chosen), knowledge_lifespan(
                          audit_lifespan(settings, device_lifespan(
                              settings, release_orphan, connectivity_lifespan(settings.connectivity_config))))))))
    app.state.pados_step_driver = driver

    def control_auth(
        request: Request,
        x_pados_control_token: Annotated[
            str | None, Header(alias=control_security.CONTROL_TOKEN_HEADER)
        ] = None,
    ) -> None:
        # The control token header alone decides when it is present (an invalid one is refused, with no cookie
        # fallback) and keeps this dependency's full authority. Only without it, and only with
        # PADOS_IDENTITY_SESSIONS_ENABLED, is a device session cookie tried; a valid session may then call only the
        # (method, route template) pairs of pados.identity.scopes.SESSION_ALLOWED, anything else is
        # SESSION_SCOPE_DENIED. With the flag off this path is never taken.
        if x_pados_control_token is None and identity_http.session_cookie_applies(settings, request):
            identity_http.authorize_control_session(settings, request)
            identity_scopes.enforce_session_scope(request)
            return
        try:
            control_security.authorize_control_request(settings, x_pados_control_token)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    ControlAuth = Annotated[None, Depends(control_auth)]
    # Exposed so tests can find every route guarded by this dependency (tests/identity/test_session_scopes.py).
    app.state.pados_control_auth = control_auth

    def guarded(handler: Callable[[], dict[str, Any] | list[dict[str, Any]]]) -> object:
        try:
            return handler()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except NoResultFound as exc:  # an unknown id is a 404, not a server error
            logger.info("control_lookup_not_found", error=type(exc).__name__)
            raise HTTPException(status_code=404, detail="NOT_FOUND") from exc
        except DataError as exc:  # a malformed id (for example not a UUID) is rejected without detail
            # Logged server-side, so a genuine data fault never disappears behind the client error.
            logger.warning("control_request_data_error", error=str(exc.orig)[:200])
            raise HTTPException(status_code=422, detail="INVALID_IDENTIFIER") from exc

    def required_payload_value(payload: dict[str, object], key: str) -> str:
        value = payload.get(key)
        if value is None or not str(value).strip():
            raise HTTPException(status_code=422, detail=f"missing required payload field: {key}")
        return str(value)

    def optional_payload_value(payload: dict[str, object], key: str) -> str | None:
        value = payload.get(key)
        return None if value is None else str(value)

    @app.get("/health")
    def health() -> dict[str, object]:
        db_status: dict[str, str]
        try:
            found = check_database(settings)
            # No credential is needed here, so the address, name, user and build of the database stay out.
            db_status = {key: found[key] for key in ("status", "pgvector") if key in found}
            status = "ok"
        except Exception as exc:  # noqa: BLE001 - /health must report degraded, never raise
            # OP-003: a stable code only. Driver text can carry hosts, database names or credentials.
            logger.warning("healthcheck_failed", error_type=type(exc).__name__)
            db_status = {"status": "error", "error": "DATABASE_UNAVAILABLE"}
            status = "degraded"
        return {
            "status": status,
            "version": __version__,
            "environment": settings.env,
            "database": db_status,
        }

    @app.get("/ready")
    def ready() -> dict[str, object]:
        try:
            check_database(settings)
        except SQLAlchemyError as exc:
            raise HTTPException(status_code=503, detail={"status": "not_ready"}) from exc
        # Reachability alone is not readiness: migrations, object root, product
        # configuration and provider routing are each assessed from authority.
        assessment = system_health(settings)
        body: dict[str, object] = {
            "dimensions": assessment["dimensions"],
            "reasons": assessment["reasons"],
            "provider_live_uat": assessment["provider_live_uat"],
        }
        # OP-003: the same decision, also expressed in the v1 health schema (Product Loop lanes required here).
        body["health"] = health_contract.readiness(
            "pados-api", __version__,
            health_contract.checks_from_system_health(assessment, product_required=True, latency_ms=None, probe_error=None)
            + (health_contract.chat_provider_check(chat_provider_mode(settings)),)).model_dump(mode="json")
        if not assessment["ready"]:
            raise HTTPException(status_code=503, detail={"status": "not_ready", **body})
        return {"status": "ready", **body}

    @app.get("/health/live")
    def health_live() -> JSONResponse:
        # OP-003 liveness: the process serves requests; no dependency is probed or claimed.
        return JSONResponse(health_contract.liveness("pados-api", __version__).model_dump(mode="json"))

    ready_probe = health_contract.SharedProbe()
    projections_probe = health_contract.SharedProbe()

    def readiness_report() -> health_contract.HealthReport:
        # OP-003 readiness: bounded, non-mutating probes. Product Loop lanes are required only when it is enabled.
        # One probe in flight per app, its result reused for two seconds (a hung database leaves one thread, not many).
        assessment, latency, error = health_contract.bounded(lambda: system_health(settings), shared=ready_probe)
        projections, _, late = health_contract.bounded(lambda: optional_configuration_checks(settings),
                                                       timeout_s=LOAD_TIMEOUT_S, shared=projections_probe)
        return health_contract.readiness(
            "pados-api", __version__,
            health_contract.checks_from_system_health(assessment, product_required=settings.product_loop_enabled,
                                             latency_ms=latency, probe_error=error)
            + (health_contract.chat_provider_check(chat_provider_mode(settings)), driver.health())
            + health_contract.document_readers_check()
            + (projections or unanswered_checks(late or "PROBE_FAILED")))

    @app.get("/health/ready")
    def health_ready() -> JSONResponse:
        report = readiness_report()
        return JSONResponse(report.model_dump(mode="json"), status_code=report.http_status)

    @app.get("/metrics")
    def metrics() -> Response:
        # OP-008: bounded counters and histograms labelled by route template, status class and stable error code
        # only (no ids, paths, queries or bodies); the same exposure class as /health. Read-only, never authority.
        return Response(METRICS.render_prometheus(), media_type="text/plain; version=0.0.4; charset=utf-8")

    @app.get("/memory/search")
    def memory_search(project_id: str, query: str, _: ControlAuth) -> dict[str, object]:
        with session_scope(settings) as session:
            rows = search_memory(
                session,
                RetrievalRequest(
                    project_id=project_id,
                    query=query,
                    purpose="api-search",
                    max_tokens=2000,
                ),
            )
        return {"status": "ok", "results": [row.__dict__ for row in rows]}

    @app.post("/memory/facts")
    def fact_add(payload: dict[str, object], _: ControlAuth) -> object:
        def _add() -> dict[str, Any]:
            requested_authority = payload.get("authority_state")
            if requested_authority is not None and str(requested_authority) != "CANDIDATE":
                raise ValueError("/memory/facts only creates CANDIDATE memory; use promotion")
            origin_type = str(payload.get("origin_type", "UNKNOWN"))
            with session_scope(settings) as session:
                memory_id = memory_service.add_memory_record(
                    session,
                    project_id=required_payload_value(payload, "project_id"),
                    memory_type="semantic",
                    title=required_payload_value(payload, "title"),
                    content_summary=required_payload_value(payload, "summary"),
                    source_type=str(payload.get("source_type", "observation")),
                    source_uri=required_payload_value(payload, "source_uri"),
                    source_hash=optional_payload_value(payload, "source_hash"),
                    source_trust_level=str(payload.get("trust_level", "OBSERVED")),
                    verification_status=str(payload.get("verification_status", "UNVERIFIED")),
                    freshness_status="CURRENT",
                    origin_type=origin_type,
                    actor_type=optional_payload_value(payload, "actor_type"),
                    actor_id=optional_payload_value(payload, "actor_id"),
                    run_id=optional_payload_value(payload, "run_id"),
                    result_ref=optional_payload_value(payload, "result_ref"),
                    evidence_ref=optional_payload_value(payload, "evidence_ref"),
                    evidence_status=str(payload.get("evidence_status", "EVIDENCE_UNAVAILABLE")),
                    provider=optional_payload_value(payload, "provider"),
                    model=optional_payload_value(payload, "model"),
                    runtime=optional_payload_value(payload, "runtime"),
                    contract_id=optional_payload_value(payload, "contract_id"),
                    operation_key=optional_payload_value(payload, "operation_key"),
                )
            return {
                "status": "ok",
                "memory_id": memory_id,
                "authority_state": "CANDIDATE",
                "authority_version": 1,
                "context_eligible": False,
                "origin_type": origin_type,
            }

        return guarded(_add)

    @app.post("/memory/facts/{memory_id}/promote")
    def fact_promote(memory_id: str, payload: dict[str, object], _: ControlAuth) -> object:
        def _promote() -> dict[str, Any]:
            with session_scope(settings) as session:
                result = memory_service.promote_memory(
                    session,
                    memory_id=memory_id,
                    project_id=required_payload_value(payload, "project_id"),
                    expected_authority_version=int(required_payload_value(payload, "expected_authority_version")),
                    authority_state=str(payload.get("authority_state", "PROMOTED")),
                    actor_type=required_payload_value(payload, "actor_type"),
                    actor_id=required_payload_value(payload, "actor_id"),
                    promotion_gate=required_payload_value(payload, "promotion_gate"),
                    evidence_ref=optional_payload_value(payload, "evidence_ref"),
                    evidence_status=str(payload.get("evidence_status", "UNKNOWN")),
                    result_ref=optional_payload_value(payload, "result_ref"),
                    promotion_reason=optional_payload_value(payload, "promotion_reason"),
                    operation_key=optional_payload_value(payload, "operation_key"),
                    expected_superseded_version=(
                        int(str(payload["expected_superseded_version"]))
                        if payload.get("expected_superseded_version") is not None
                        else None
                    ),
                )
            return {"status": "ok", "promotion": result}

        return guarded(_promote)

    @app.post("/context/assemble")
    def assemble(payload: dict[str, object], _: ControlAuth) -> dict[str, object]:
        with session_scope(settings) as session:
            packet_payload = context_packet.assemble_context_packet(
                session,
                request=RetrievalRequest(
                    project_id=str(payload["project_id"]),
                    query=str(payload["query"]),
                    purpose=str(payload["purpose"]),
                    max_tokens=int(str(payload.get("max_tokens", 2400))),
                ),
                request_id=str(payload.get("request_id", "api")),
            )
        return packet_payload

    @app.get("/control/health")
    def control_health() -> dict[str, object]:
        return {
            "status": "ok",
            "bind_host": settings.api_host,
            "localhost_only": settings.api_host in {"127.0.0.1", "localhost"},
            "worker_execution": "PENDING_WORKER_ROUTER",
        }

    @app.get("/control/projects")
    def control_projects(_: ControlAuth) -> object:
        return guarded(lambda: {"status": "ok", "projects": _list_projects()})

    def _list_projects() -> list[dict[str, Any]]:
        with session_scope(settings) as session:
            return [dict(row) for row in control_service.list_projects(session)]

    @app.get("/control/projects/{project_id}")
    def control_project(project_id: str, _: ControlAuth) -> object:
        return guarded(lambda: {"status": "ok", "project": _get_project(project_id)})

    def _get_project(project_id: str) -> dict[str, Any]:
        with session_scope(settings) as session:
            return dict(control_service.get_project(session, project_id))

    @app.get("/control/projects/{project_id}/activity")
    def control_project_activity(project_id: str, _: ControlAuth) -> object:
        return guarded(lambda: {"status": "ok", "activity": _project_activity(project_id)})

    def _project_activity(project_id: str) -> list[dict[str, Any]]:
        with session_scope(settings) as session:
            return [dict(row) for row in control_service.project_activity(session, project_id)]

    @app.get("/control/projects/{project_id}/context-summary")
    def control_context_summary(project_id: str, _: ControlAuth) -> object:
        return guarded(lambda: {"status": "ok", "context": _context_summary(project_id)})

    def _context_summary(project_id: str) -> dict[str, Any]:
        with session_scope(settings) as session:
            return dict(control_service.context_summary(session, project_id))

    @app.post("/control/projects/{project_id}/messages")
    def control_add_message(project_id: str, payload: MessageCreate, _: ControlAuth) -> object:
        if payload.project_id != project_id:
            raise HTTPException(status_code=403, detail="cross-project message blocked")
        control_security.assert_request_safe(payload.model_dump(), max_bytes=settings.control_request_max_bytes)

        def _add() -> dict[str, Any]:
            with session_scope(settings) as session:
                return dict(control_service.add_message(session, payload.model_dump()))

        return guarded(lambda: {"status": "ok", "message": _add()})

    @app.get("/control/projects/{project_id}/messages")
    def control_get_messages(project_id: str, _: ControlAuth) -> object:
        def _list() -> list[dict[str, Any]]:
            with session_scope(settings) as session:
                return [dict(row) for row in control_service.list_messages(session, project_id)]

        return guarded(lambda: {"status": "ok", "messages": _list()})

    def create_work_request_entry(payload: WorkRequestCreate) -> object:
        """The one work-request creation path. Callers authorize first: ``control_auth`` for the control route, a
        bound actor with ``contributor`` on the project for the identity actor route (design §4)."""
        control_security.assert_request_safe(payload.model_dump(), max_bytes=settings.control_request_max_bytes)

        def _create() -> dict[str, Any]:
            if payload.requested_capability is None:
                with session_scope(settings) as session:
                    return dict(control_service.create_work_request(
                        session, payload.model_dump(exclude={"requested_capability"})))
            # The envelope binds the ScopeVersion the later plan, route and acceptance checks read the same way.
            scope_version = scope_authority.read_current_scope_version(settings, payload.project_id)
            with session_scope(settings) as session:
                return dict(work_request_capture.create_captured_work_request(
                    session, payload, scope_version=scope_version, now=datetime.now(UTC)))

        return guarded(lambda: {"status": "ok", "work_request": _create()})

    @app.post("/control/work-requests")
    def control_work_request(payload: WorkRequestCreate, _: ControlAuth) -> object:
        return create_work_request_entry(payload)

    @app.get("/control/work-requests/{request_id}")
    def control_get_work_request(request_id: str, _: ControlAuth) -> object:
        def _get() -> dict[str, Any]:
            with session_scope(settings) as session:
                return dict(control_service.get_work_request(session, request_id))

        return guarded(lambda: {"status": "ok", "work_request": _get()})

    @app.post("/control/work-requests/{request_id}/route")
    def control_route_work_request(request_id: str, payload: WorkRequestRoute, _: ControlAuth) -> object:
        control_security.assert_request_safe(payload.model_dump(), max_bytes=settings.control_request_max_bytes)
        # The control API is structurally the CONTROL_API surface and never a plan step:
        # a client cannot claim TASK_LOOP or a step sequence (RC2 D1 actor binding).
        route = payload.model_copy(update={"surface": "CONTROL_API", "step_sequence": None})

        def _route() -> dict[str, Any]:
            refresh_devices(settings)  # before the transaction: a slow device must not hold its locks
            with session_scope(settings) as session:
                routed = worker_service.route_work_request(
                    session,
                    request_id=request_id,
                    route=route,
                    settings=settings,
                    artifact_root=artifact_root(settings),
                    defer_model_execution=True,
                )
            job = routed["job"]
            if job.get("worker_type") == "OLLAMA" and job.get("status") == "ROUTED":
                # The model runs after the routing transaction commits (RC2 SEC-9).
                routed = {**routed, "job": worker_service.execute_routed_model_job(
                    settings, str(job["id"]), session_factory=session_scope)}
            return routed

        return guarded(lambda: {"status": "ok", **_route()})

    @app.get("/control/approvals")
    def control_approvals(_: ControlAuth) -> object:
        def _list() -> list[dict[str, Any]]:
            with session_scope(settings) as session:
                return [dict(row) for row in control_service.list_approvals(session)]

        return guarded(lambda: {"status": "ok", "approvals": _list()})

    @app.post("/control/approvals")
    def control_create_approval(payload: ApprovalCreate, _: ControlAuth) -> object:
        control_security.assert_request_safe(payload.model_dump(), max_bytes=settings.control_request_max_bytes)

        def _create() -> dict[str, Any]:
            with session_scope(settings) as session:
                return dict(control_service.create_approval(session, payload.model_dump()))

        return guarded(lambda: {"status": "ok", "approval": _create()})

    @app.get("/control/approvals/{approval_id}")
    def control_get_approval(approval_id: str, _: ControlAuth) -> object:
        def _get() -> dict[str, Any]:
            with session_scope(settings) as session:
                return dict(control_service.get_approval(session, approval_id))

        return guarded(lambda: {"status": "ok", "approval": _get()})

    def _decide(approval_id: str, payload: ApprovalDecision, status: str) -> object:
        def _apply() -> dict[str, Any]:
            with session_scope(settings) as session:
                return dict(
                    control_service.decide_approval(
                        session,
                        approval_id,
                        version=payload.version,
                        status=status,
                        reason=payload.reason,
                        idempotency_key=payload.idempotency_key,
                    )
                )

        return guarded(lambda: {"status": "ok", "approval": _apply()})

    @app.post("/control/approvals/{approval_id}/approve")
    def control_approve(approval_id: str, payload: ApprovalDecision, _: ControlAuth) -> object:
        return _decide(approval_id, payload, "APPROVED")

    @app.post("/control/approvals/{approval_id}/reject")
    def control_reject(approval_id: str, payload: ApprovalDecision, _: ControlAuth) -> object:
        return _decide(approval_id, payload, "REJECTED")

    @app.post("/control/approvals/{approval_id}/revise")
    def control_revise(approval_id: str, payload: ApprovalDecision, _: ControlAuth) -> object:
        return _decide(approval_id, payload, "REVISION_REQUESTED")

    @app.post("/control/approvals/{approval_id}/revoke")
    def control_revoke(approval_id: str, payload: ApprovalDecision, _: ControlAuth) -> object:
        """Withdraw a WORK_ROUTE approval: nothing new routes under it; a running loop waits for a human."""
        def _apply() -> dict[str, Any]:
            with session_scope(settings) as session:
                return dict(control_service.revoke_approval(
                    session, approval_id, version=payload.version, reason=payload.reason,
                    idempotency_key=payload.idempotency_key,
                ))

        return guarded(lambda: {"status": "ok", "approval": _apply()})

    @app.post("/control/projections/render")
    def control_render_projection(payload: ProjectionRenderRequest, _: ControlAuth) -> object:
        control_security.assert_request_safe(payload.model_dump(), max_bytes=settings.control_request_max_bytes)
        control_security.resolve_vault_path(__import__("pathlib").Path(payload.vault_root), "PADOS")
        project: dict[str, object] = payload.projects[0] if payload.projects else {"name": "PADOS"}
        return {
            "status": "ok",
            "markdown": projections.render_project_markdown(project, payload.existing_markdown),
            "canvas": projections.render_command_center_canvas(payload.projects, payload.existing_canvas),
        }

    @app.get("/control/sync/events")
    def control_sync_events(
        _: ControlAuth,
        cursor: Annotated[int, Query(ge=0)] = 0,
    ) -> object:
        def _events() -> list[dict[str, Any]]:
            with session_scope(settings) as session:
                return [dict(row) for row in control_service.sync_events(session, cursor)]

        return guarded(lambda: {"status": "ok", "events": _events()})

    @app.get("/control/jobs")
    def control_jobs(_: ControlAuth) -> object:
        def _jobs() -> list[dict[str, Any]]:
            with session_scope(settings) as session:
                return worker_service.list_jobs(session)

        return guarded(lambda: {"status": "ok", "jobs": _jobs()})

    @app.get("/control/jobs/{job_id}")
    def control_job(job_id: str, _: ControlAuth) -> object:
        def _job() -> dict[str, Any]:
            with session_scope(settings) as session:
                return worker_service.get_job(session, job_id)

        return guarded(lambda: {"status": "ok", "job": _job()})

    @app.get("/control/jobs/{job_id}/artifacts")
    def control_job_artifacts(job_id: str, _: ControlAuth) -> object:
        def _artifacts() -> list[dict[str, Any]]:
            with session_scope(settings) as session:
                return worker_service.list_job_artifacts(session, job_id)

        return guarded(lambda: {"status": "ok", "job_id": job_id, "artifacts": _artifacts()})

    @app.post("/control/jobs/{job_id}/cancel")
    def control_cancel_job(job_id: str, _: ControlAuth) -> object:
        def _cancel() -> dict[str, Any]:
            with session_scope(settings) as session:
                return worker_service.cancel_job(session, job_id)

        return guarded(lambda: {"status": "ok", "job": _cancel()})

    @app.get("/control/workers")
    def control_workers(_: ControlAuth, project_id: UUID | None = None) -> object:
        # A local model is authorized per project, so its availability is only known for a named one.
        workers = worker_registry.discover_workers(settings, project_id=str(project_id) if project_id else None)
        return {"status": "ok", **worker_registry.worker_lists(workers)}

    @app.get("/control/workers/{worker_id}/health")
    def control_worker_health(worker_id: str, _: ControlAuth) -> object:
        workers = worker_registry.discover_workers(settings)
        if worker_id not in workers:
            raise HTTPException(status_code=404, detail="worker not found")
        return {"status": "ok", "health": worker_registry.worker_health_payload(workers[worker_id])}

    @app.post("/control/task-goals")
    def control_task_goal(payload: TaskGoalCreate, _: ControlAuth) -> object:
        control_security.assert_request_safe(payload.model_dump(), max_bytes=settings.control_request_max_bytes)

        def _create() -> dict[str, Any]:
            with session_scope(settings) as session:
                return loop_service.create_task_goal(session, payload)

        return guarded(lambda: {"status": "ok", "task_goal": _create()})

    @app.get("/control/task-goals/{goal_id}")
    def control_get_task_goal(goal_id: str, _: ControlAuth) -> object:
        def _get() -> dict[str, Any]:
            with session_scope(settings) as session:
                return loop_service.get_task_goal(session, goal_id)

        return guarded(lambda: {"status": "ok", "task_goal": _get()})

    @app.post("/control/task-plans")
    def control_task_plan(payload: TaskPlanCreate, _: ControlAuth) -> object:
        control_security.assert_request_safe(payload.model_dump(), max_bytes=settings.control_request_max_bytes)

        def _create() -> dict[str, Any]:
            with session_scope(settings) as session:
                return loop_service.create_task_plan(session, payload, settings=settings)

        return guarded(lambda: {"status": "ok", "task_plan": _create()})

    @app.get("/control/task-plans/{plan_id}")
    def control_get_task_plan(plan_id: str, _: ControlAuth) -> object:
        def _get() -> dict[str, Any]:
            with session_scope(settings) as session:
                return loop_service.get_task_plan(session, plan_id)

        return guarded(lambda: {"status": "ok", "task_plan": _get()})

    @app.post("/control/loops")
    def control_create_loop(payload: LoopCreate, _: ControlAuth) -> object:
        control_security.assert_request_safe(payload.model_dump(), max_bytes=settings.control_request_max_bytes)

        def _create() -> dict[str, Any]:
            with session_scope(settings) as session:
                return loop_service.create_loop(session, payload)

        return guarded(lambda: {"status": "ok", "loop": _create()})

    @app.get("/control/loops")
    def control_loops(_: ControlAuth) -> object:
        def _list() -> list[dict[str, Any]]:
            with session_scope(settings) as session:
                return loop_service.list_loops(session)

        return guarded(lambda: {"status": "ok", "loops": _list()})

    @app.get("/control/loops/{loop_id}")
    def control_get_loop(loop_id: str, _: ControlAuth) -> object:
        def _get() -> dict[str, Any]:
            with session_scope(settings) as session:
                return {"loop": loop_service.get_loop(session, loop_id), "driver": driver.about(session, loop_id)}

        return guarded(lambda: {"status": "ok", **_get()})

    @app.post("/control/loops/{loop_id}/result-candidate")
    def control_submit_result_candidate(loop_id: str, _: ControlAuth) -> object:
        """Submit a completed loop for governed verification; this endpoint never accepts or commits it."""
        def _submit() -> dict[str, Any]:
            with session_scope(settings) as session:
                loop = loop_service.get_loop(session, loop_id)
                current_scope_version = scope_authority.read_current_scope_version(
                    settings, str(loop["project_id"])
                )
                row = loop_acceptance.submit_result_candidate(
                    session,
                    loop_id,
                    current_scope_version=current_scope_version,
                )
                return loop_acceptance.submission_projection(row)

        return guarded(lambda: {"status": "ok", "candidate": _submit()})

    @app.post("/control/loops/{loop_id}/start")
    def control_start_loop(loop_id: str, _: ControlAuth) -> object:
        def _start() -> dict[str, Any]:
            with session_scope(settings) as session:
                return loop_service.start_loop(session, loop_id, owner_instance="control-api")

        return guarded(lambda: {"status": "ok", "loop": _start()})

    @app.post("/control/loops/{loop_id}/step")
    def control_step_loop(loop_id: str, payload: dict[str, str], _: ControlAuth) -> object:
        control_security.assert_request_safe(payload, max_bytes=settings.control_request_max_bytes)

        def _step() -> dict[str, Any]:
            # A local-model call runs after the routing transaction commits (RC2 SEC-9).
            return memories.step(settings, loop_id=loop_id, artifact_root=artifact_root(settings),
                             idempotency_key=payload["idempotency_key"], session_factory=session_scope)

        return guarded(lambda: {"status": "ok", **_step()})

    @app.post("/control/loops/{loop_id}/pause")
    def control_pause_loop(loop_id: str, _: ControlAuth) -> object:
        return guarded(lambda: {"status": "ok", "loop": pause_run(settings, loop_id, session_factory=session_scope)})

    @app.post("/control/loops/{loop_id}/resume")
    def control_resume_loop(loop_id: str, _: ControlAuth) -> object:
        return guarded(lambda: {"status": "ok", "loop": resume_run(settings, loop_id, session_factory=session_scope)})

    @app.post("/control/loops/{loop_id}/cancel")
    def control_cancel_loop(loop_id: str, _: ControlAuth) -> object:
        # Also ends the registered command or the model call that the run is waiting for.
        return guarded(lambda: {"status": "ok", "loop": cancel_run(settings, loop_id, session_factory=session_scope)})

    @app.get("/control/loops/{loop_id}/iterations")
    def control_loop_iterations(loop_id: str, _: ControlAuth) -> object:
        def _iterations() -> list[dict[str, Any]]:
            with session_scope(settings) as session:
                return loop_service.loop_iterations(session, loop_id)

        return guarded(lambda: {"status": "ok", "iterations": _iterations()})

    @app.get("/control/loops/{loop_id}/events")
    def control_loop_events(loop_id: str, _: ControlAuth) -> object:
        def _events() -> list[dict[str, Any]]:
            with session_scope(settings) as session:
                return loop_service.loop_events(session, loop_id)

        return guarded(lambda: {"status": "ok", "events": _events()})

    # The Control Center's product work loop: project creation, Markdown documents and read-only projections, behind
    # the same control_auth (pados.control.product_routes). Session factory resolved per call (tests replace it).
    register_product_control_routes(app, settings, control_auth=Depends(control_auth),
                                    session_scope=lambda chosen: session_scope(chosen))
    # AI providers (pados.providers.routes): list, owner setup (can only narrow) and diagnostics, same control_auth.
    provider_diagnostics = register_provider_routes(app, settings, control_auth=Depends(control_auth))
    # Project knowledge (pados.project_knowledge.routes): always scoped by the project in the path, same control_auth.
    knowledge = register_knowledge_routes(app, settings, control_auth=Depends(control_auth))
    # Goals, planning, memory and Obsidian (pados.api.project_surfaces), same control_auth.
    register_project_surfaces(app, settings, control_auth=Depends(control_auth), knowledge=knowledge,
                              session_scope=lambda chosen: session_scope(chosen))
    # Models, capacity, usage and prices (pados.runtime_plane.routes) and AI Chat (pados.chat.routes), same control_auth.
    register_runtime_plane_routes(app, settings, control_auth=Depends(control_auth), diagnostics=provider_diagnostics,
                                  session_scope=lambda chosen: session_scope(chosen))
    register_chat_routes(app, ChatService(settings, lambda chosen: session_scope(chosen),
                                          planner=ModelPlanner(settings, provider_diagnostics), knowledge=knowledge),
                         control_auth=Depends(control_auth))

    def integrated_local_guard(request: Request) -> None:
        if not is_local_request(request):
            raise HTTPException(status_code=403, detail="local operator surfaces only")
        if settings.api_host not in {"127.0.0.1", "localhost"}:
            raise HTTPException(status_code=503, detail="operator surfaces require localhost binding")

    @app.get("/api/projects", dependencies=[Depends(control_auth)])
    def integrated_projects(
        request: Request,
        q: Annotated[str, Query(max_length=200)] = "",
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict[str, Any]:
        integrated_local_guard(request)
        try:
            corpus_payload = corpus_operator.list_projects(include_corpus_status=False)
            operational_db_settings = operational_settings(corpus_operator.configuration(), base=settings)
            engine = get_engine(operational_db_settings)
            try:
                with Session(engine) as session:
                    web_payload = web_service.list_projects(session, engine, query=q, page=page, page_size=page_size)
            finally:
                engine.dispose()
        except corpus_operator.OperatorError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"code": exc.code, "message": exc.message, "write_occurred": exc.write_occurred},
            ) from exc
        except SQLAlchemyError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "OPERATIONAL_UNAVAILABLE",
                    "message": "operational project authority is unavailable",
                    "write_occurred": False,
                },
            ) from exc
        corpus_by_id = {str(item["id"]): item for item in corpus_payload["projects"]}
        projects = [{**item, **({"corpus_status": corpus_by_id[str(item["id"])].get("corpus_status")} if "corpus_status" in corpus_by_id.get(str(item["id"]), {}) else {})} for item in web_payload["projects"]]
        return {**corpus_payload, "projects": projects, "pagination": web_payload["pagination"]}

    @app.get("/api/projects/{project_id}", dependencies=[Depends(control_auth)])
    def integrated_project(project_id: str, request: Request) -> dict[str, Any]:
        integrated_local_guard(request)
        corpus_payload = corpus_operator.get_project(project_id)
        operational_db_settings = operational_settings(corpus_operator.configuration(), base=settings)
        engine = get_engine(operational_db_settings)
        try:
            with Session(engine) as session:
                web_payload = web_service.get_project(session, engine, project_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="project not found") from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="project unavailable") from exc
        finally:
            engine.dispose()
        project = {**corpus_payload["project"], **web_payload["project"]}
        return {**corpus_payload, "project": project}

    register_corpus_routes(app, settings, content_auth=Depends(control_auth), include_project_routes=False)
    register_web_routes(app, settings, control_auth=Depends(control_auth), include_project_routes=False)
    register_operations_routes(app, settings, control_auth=Depends(control_auth))
    register_operations_control_routes(app, settings, Depends(control_auth), session_scope, readiness_report)
    register_external_integration_routes(app, settings, control_auth=Depends(control_auth))
    register_extension_routes(app, settings, control_auth=Depends(control_auth))
    register_graph_routes(app, settings)
    register_product_loop_routes(app, settings, related=memories.find)
    mount_remote(app, settings)
    # Unified Identity & Session: /identity/v1 (IDENTITY_DISABLED unless PADOS_IDENTITY_SESSIONS_ENABLED). Phase 2
    # adds OIDC sign-in and the actor surface, whose one write delegates to the work-request entry above.
    mount_identity(app, settings, create_work_request=create_work_request_entry)
    mount_acceptance_keys(app, settings)  # the owner's security keys; accepting a result on this computer
    app.add_middleware(LoopbackHostGuard, origins=settings.identity_origins)  # DNS rebinding: before every route
    # OP-001: outermost layer, so the request context and error envelope also cover every route above.
    install_operability(app, component="api")
    return app


app = create_app()
