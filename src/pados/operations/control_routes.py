# SPDX-License-Identifier: AGPL-3.0-only
"""Control routes of the Operations page: health, storage, logs, backups, identity audit and metrics.

A paired browser may read and may check a backup. Deleting is for the control token only
(``pados.identity.scopes.SESSION_DENIED``). There is no route that creates or restores a backup, see
``pados.operations.backup_sets``.
"""
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from pados.config import Settings, artifact_root
from pados.control.product_routes import SessionFactory
from pados.control.resource_summary import load_policy
from pados.identity.audit import EventType, Outcome
from pados.identity.audit_store import AuditDelivery, audit_engine, list_events
from pados.identity.sessions import IdentityService
from pados.install.backup_errors import BackupError
from pados.operability.health import HealthReport
from pados.operability.log_settings import log_status
from pados.operability.metrics import CATALOG, METRICS
from pados.operations import backup_sets, storage_cleanup, storage_usage
from pados.project_knowledge.errors import KnowledgeError

_NOT_FOUND = frozenset({"BACKUP_NOT_FOUND"})


class CleanupConfirmation(BaseModel):
    """The two values of the preview that the operator confirms."""

    model_config = ConfigDict(extra="forbid")

    plan_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    generated_at: str = Field(max_length=64)


def _guarded(call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return {"status": "ok", **call()}
    except (storage_cleanup.CleanupRefused, BackupError) as error:
        raise HTTPException(404 if error.code in _NOT_FOUND else 409, detail=error.code) from error
    except SQLAlchemyError as error:
        raise HTTPException(503, detail="DATABASE_UNAVAILABLE") from error


def shown_path(path: Path) -> str:
    """The folder as the terminal commands of the page can use it, without naming the person's account."""
    try:
        return f"$HOME/{path.resolve().relative_to(Path.home().resolve()).as_posix()}"
    except ValueError:
        return str(path)


def logs_view(settings: Settings) -> dict[str, Any]:
    status = log_status(settings)
    found: dict[str, dict[str, Any]] = {}
    for segment in status.segments:
        row = found.setdefault(segment.component, {"component": segment.component, "files": 0, "bytes": 0})
        row["files"], row["bytes"] = row["files"] + 1, row["bytes"] + segment.path.stat().st_size
    policy = status.policy
    return {"directory": shown_path(policy.directory), "max_bytes": policy.max_bytes, "max_files": policy.files,
            "limit_per_component_bytes": policy.max_bytes * policy.files, "components": list(found.values()),
            "earlier_files": len(status.other_files),
            "settings": ["PADOS_LOG_DIR", "PADOS_LOG_MAX_BYTES", "PADOS_LOG_FILES"]}


def metrics_view() -> dict[str, Any]:
    samples = [line for line in METRICS.render_prometheus().splitlines() if line and not line.startswith("#")]
    rejected = sum(float(line.rsplit(" ", 1)[1]) for line in samples if line.startswith("pados_metrics_rejected_total"))
    return {"endpoint": "/metrics", "format": "Prometheus text 0.0.4", "declared": len(CATALOG),
            "samples": len(samples), "rejected": int(rejected)}


def _delivery(request: Request, settings: Settings) -> AuditDelivery:
    """The running server's own delivery. Without one (an app that was never started) a new one is kept."""
    state = request.app.state
    known: AuditDelivery | None = getattr(state, "pados_identity_audit", None)
    if known is None:
        service: IdentityService = getattr(state, "pados_identity", None) or IdentityService(settings)
        known = state.pados_identity_audit = AuditDelivery(service, audit_engine(settings))
    return known


def identity_audit_view(delivery: AuditDelivery, **filters: Any) -> dict[str, Any]:
    """Stored events. What still waits on disk is delivered first, so that an event just made is in the answer."""
    try:
        delivery.run_once()
        events = list_events(delivery.engine, **filters)
        return {"available": True, "events": events, "waiting_bytes": delivery.waiting_bytes(),
                "next_before": events[-1]["seq"] if len(events) == filters["limit"] else None}
    except (SQLAlchemyError, OSError):
        return {"available": False, "events": [], "waiting_bytes": delivery.waiting_bytes(), "next_before": None}


def _original_bytes(request: Request) -> dict[str, int] | None:
    """What the projects keep of their imported files; unknown while the corpus database is not usable."""
    knowledge = getattr(request.app.state, "pados_knowledge", None)
    try:
        return None if knowledge is None else dict(knowledge.library.original_bytes())
    except KnowledgeError:
        return None


def register_operations_control_routes(app: FastAPI, settings: Settings, control_auth: Any,
                                       session_scope: SessionFactory,
                                       readiness: Callable[[], HealthReport]) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get("/control/operations/health")
    def operations_health(_: ControlAuth) -> dict[str, Any]:
        """The report of /health/ready, always with status 200: a page must be able to show what is not ready."""
        return {"status": "ok", "health": readiness().model_dump(mode="json")}

    @app.get("/control/operations/summary")
    def operations_summary(_: ControlAuth) -> dict[str, Any]:
        return _guarded(lambda: {"logs": logs_view(settings), "metrics": metrics_view()})

    @app.get("/control/operations/storage")
    def operations_storage(request: Request, _: ControlAuth) -> dict[str, Any]:
        def read() -> dict[str, Any]:
            policy, policy_status = load_policy(settings)
            with session_scope(settings) as session:
                usage = storage_usage.project_usage(session, settings, policy.budget, _original_bytes(request))
            return {"policy_status": policy_status, **usage, "model_caches": storage_usage.model_caches(settings)}

        return _guarded(read)

    @app.get("/control/operations/storage/duplicates")
    def operations_duplicates(_: ControlAuth) -> dict[str, Any]:
        return _guarded(lambda: storage_usage.duplicates([artifact_root(settings)]))

    @app.get("/control/operations/storage/cleanup")
    def operations_cleanup_preview(_: ControlAuth) -> dict[str, Any]:
        return _guarded(lambda: {"plan": storage_cleanup.preview(settings)})

    @app.post("/control/operations/storage/cleanup")
    def operations_cleanup(body: CleanupConfirmation, _: ControlAuth) -> dict[str, Any]:
        return _guarded(lambda: {"result": storage_cleanup.apply(settings, plan_hash=body.plan_hash,
                                                                 generated_at=body.generated_at)})

    @app.get("/control/operations/backups")
    def operations_backups(_: ControlAuth) -> dict[str, Any]:
        root = backup_sets.backup_root(settings)
        return _guarded(lambda: {"directory": shown_path(root), "cold_storage_configured": bool(settings.cold_storage_root),
                                 "listing": backup_sets.list_sets(root)})

    @app.post("/control/operations/backups/{name}/verify")
    def operations_verify(name: str, _: ControlAuth) -> dict[str, Any]:
        return _guarded(lambda: {"check": backup_sets.verify_set(backup_sets.backup_root(settings), name)})

    @app.get("/control/operations/identity-audit")
    def operations_identity_audit(  # noqa: PLR0913 - one query parameter per filter
        request: Request, _: ControlAuth,
        event_type: EventType | None = None, outcome: Outcome | None = None,
        subject: Annotated[str | None, Query(max_length=128)] = None, since: datetime | None = None,
        before: Annotated[int | None, Query(ge=1)] = None, limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict[str, Any]:
        moment = since if since is None or since.tzinfo is not None else since.replace(tzinfo=UTC)
        return _guarded(lambda: identity_audit_view(
            _delivery(request, settings), event_type=event_type, outcome=outcome, subject=subject or None, since=moment,
            before=before, limit=limit))

