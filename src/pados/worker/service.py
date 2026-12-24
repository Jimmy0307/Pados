# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable, Coroutine, Mapping
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, NoReturn

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session

from pados.control.approval_subject import (
    APPROVAL_CONSUMED,
    APPROVAL_EXPIRED,
    APPROVAL_NOT_APPROVED,
    APPROVAL_PROJECT_MISMATCH,
    APPROVAL_REF_NOT_FOUND,
    APPROVAL_REQUEST_MISMATCH,
    APPROVAL_SCOPE_MISMATCH,
    APPROVAL_REVOKED,
    APPROVAL_SCOPE_VERSION_STALE,
    NON_ROUTABLE_REQUEST_STATUSES,
    PROJECT_NOT_ACTIVE,
    REQUEST_NOT_ROUTABLE,
    ApprovalOperation,
    WorkRouteSubject,
    find_operation,
    load_bound_subject,
    match_route,
    scope_version_is_current,
    subject_hash,
)
from pados.logging_config import get_logger
from pados.loop import scope_authority
from pados.memory import packet as context_packet
from pados.memory.related import related_to
from pados.memory.retrieval import RetrievalRequest
from pados.memory.security import assert_memory_content, assert_no_secret
from pados.memory.task_query import task_query
from pados.operability.context import operation_scope, trace_fields
from pados.operability.metrics import METRICS
from pados.operability.resilience import DeadlineExceeded, capped_timeout
from pados.operability.stop_signal import POLL_SECONDS, StepStopped, is_watched, raise_if_stopped
from pados.providers.execution_binding import ExecutionBindingRefused, ExecutionIntent
from pados.providers.factory import build_chat_provider
from pados.providers.ollama import MeasuredChatProvider
from pados.resources.capability_profile import OutputConstraint
from pados.runtime_plane.usage import record_measured_call
from pados.worker import device_jobs
from pados.work_kinds.inputs import model_material
from pados.worker.command import run_registered_command
from pados.worker.handoff import build_handoff, stable_json, write_handoff_artifacts
from pados.worker import step_inputs
from pados.worker.prompt import ModelPrompt, ModelWindow, build_device_prompt, build_model_prompt
from pados.worker.registry import capability_registry, discover_workers
from pados.worker.router import select_worker
from pados.worker.schemas import (
    CommandInvocation,
    ErrorCode,
    JobStatus,
    RouteRequest,
    WorkerAvailability,
    WorkerType,
)

LOGGER = logging.getLogger("pados.worker.service")
_LOG = get_logger("pados.worker")
NON_TERMINAL_JOB_STATUSES = frozenset({"ROUTED", "QUEUED", "RUNNING", "VALIDATING"})
_JOB_ENDED = frozenset({"JOB_SUCCEEDED", "JOB_FAILED", "JOB_BLOCKED", "JOB_TIMED_OUT", "JOB_CANCELLED"})
# RC2 EXEC-1: a selected worker this process cannot execute for the route is refused, never left ROUTED.
ROUTE_HAS_NO_EXECUTOR = "ROUTE_HAS_NO_EXECUTOR"


def _event(session: Session, job_id: str, project_id: str, event_type: str, payload: dict[str, Any]) -> None:
    trace = trace_fields()
    if trace and "trace" not in payload:
        payload = {**payload, "trace": trace}  # OP-001: identifiers only; never read as authority
    session.execute(
        text(
            """
            INSERT INTO worker_job_events(job_id, project_id, event_type, payload_json)
            VALUES (CAST(:job_id AS uuid), CAST(:project_id AS uuid), :event_type, CAST(:payload_json AS jsonb))
            """
        ),
        {
            "job_id": job_id,
            "project_id": project_id,
            "event_type": event_type,
            "payload_json": json.dumps(payload, sort_keys=True),
        },
    )
    if event_type in _JOB_ENDED:
        step_inputs.forget_pictures(session, job_id)


def record_job_event(
    session: Session, job_id: str, project_id: str, event_type: str, payload: dict[str, Any]
) -> None:
    """Append a worker_job_events row (for callers outside the worker service, e.g. loop cancellation)."""
    _event(session, job_id, project_id, event_type, payload)


def expire_overdue_jobs(session: Session, project_id: str) -> int:
    """Time out active project jobs whose persisted route deadline has elapsed."""
    rows = session.execute(
        text(
            """
            UPDATE worker_jobs
            SET status = 'TIMED_OUT', error_code = 'JOB_DEADLINE_EXCEEDED',
                completed_at = now(), validation_status = 'FAILED'
            WHERE project_id = CAST(:project_id AS uuid)
              AND status IN ('ROUTED', 'QUEUED', 'RUNNING', 'VALIDATING')
              AND now() > queued_at + timeout_seconds * interval '1 second'
            RETURNING id, project_id
            """
        ),
        {"project_id": project_id},
    ).mappings().all()
    for row in rows:
        _event(
            session,
            str(row["id"]),
            str(row["project_id"]),
            "JOB_TIMED_OUT",
            {"error_code": "JOB_DEADLINE_EXCEEDED"},
        )
    return len(rows)


def list_jobs(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(text("SELECT * FROM worker_jobs ORDER BY queued_at DESC LIMIT 100")).mappings().all()
    return [dict(row) for row in rows]


def get_job(session: Session, job_id: str) -> dict[str, Any]:
    row = session.execute(text("SELECT * FROM worker_jobs WHERE id = CAST(:id AS uuid)"), {"id": job_id}).mappings().one()
    return dict(row)


def list_job_artifacts(session: Session, job_id: str) -> list[dict[str, Any]]:
    """The execution evidence a job recorded (type, workspace-relative path, SHA-256); read-only."""
    rows = session.execute(
        text("SELECT artifact_type, path, sha256, created_at FROM worker_job_artifacts "
             "WHERE job_id = CAST(:id AS uuid) ORDER BY created_at, id"),
        {"id": job_id},
    ).mappings().all()
    return [dict(row) for row in rows]


def cancel_job(session: Session, job_id: str) -> dict[str, Any]:
    current = get_job(session, job_id)
    if current["status"] in {"SUCCEEDED", "FAILED", "BLOCKED", "CANCELLED", "TIMED_OUT"}:
        return current
    row = session.execute(
        text(
            """
            UPDATE worker_jobs
            SET status = 'CANCELLED', completed_at = now(), result_summary = 'cancelled by control API'
            WHERE id = CAST(:id AS uuid)
            RETURNING *
            """
        ),
        {"id": job_id},
    ).mappings().one()
    _event(session, job_id, str(row["project_id"]), "JOB_CANCELLED", {"reason": "control_api"})
    return dict(row)


@dataclass(frozen=True)
class RouteAuthorization:
    """A route the approval subject covers: the locked request and the matched operation."""

    request: dict[str, Any]
    subject: WorkRouteSubject
    operation: ApprovalOperation


def _record_route_refusal(
    session: Session,
    code: str,
    *,
    request_id: str,
    route: RouteRequest,
    project_id: str | None,
    subject_hash: str | None,
) -> None:
    """Commit a ROUTE_REFUSED audit row on an independent transaction.

    The caller's transaction is rolled back after the refusal, so the audit row
    must not depend on it. ``project_id`` is kept in the payload only: the row's
    project column stays NULL so the independent insert never waits on a project
    row that the caller's own uncommitted transaction may hold.
    """
    payload = {
        "code": code,
        "approval_id": route.approval_id,
        "request_id": request_id,
        "project_id": project_id,
        "capability_id": route.capability_id.value,
        "command_id": route.command_id,
        "surface": route.surface,
        "step_sequence": route.step_sequence,
        "subject_hash": subject_hash,
        **({"trace": trace_fields()} if trace_fields() else {}),
    }
    _LOG.warning("worker.route.refused", outcome="rejected", error_code=code, capability_id=route.capability_id.value,
                 surface=route.surface)
    bind = session.get_bind()
    engine = bind if isinstance(bind, Engine) else bind.engine
    try:
        with engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '2s'"))
            connection.execute(
                text(
                    """
                    INSERT INTO control_sync_events(project_id, event_type, payload_json)
                    VALUES (NULL, 'ROUTE_REFUSED', CAST(:payload_json AS jsonb))
                    """
                ),
                {"payload_json": json.dumps(payload, sort_keys=True)},
            )
    except SQLAlchemyError:
        # The route is refused regardless; a lost audit row must be visible to operators.
        LOGGER.exception("ROUTE_REFUSED audit row could not be committed (code=%s)", code)


def _refuse(
    session: Session,
    code: str,
    *,
    request_id: str,
    route: RouteRequest,
    project_id: str | None,
    subject_hash: str | None,
) -> NoReturn:
    _record_route_refusal(
        session, code, request_id=request_id, route=route, project_id=project_id, subject_hash=subject_hash
    )
    raise PermissionError(code)


def _authorize_subject(
    approval: Mapping[str, Any],
    request: Mapping[str, Any],
    *,
    request_id: str,
    route: RouteRequest,
    settings: Any,
) -> tuple[WorkRouteSubject, ApprovalOperation]:
    """Checks 1-8 of the RC2 D1 binding, in order; raises PermissionError(<code>)."""
    project_id = str(request["project_id"])
    if str(approval["project_id"]) != project_id:
        raise PermissionError(APPROVAL_PROJECT_MISMATCH)
    if approval["status"] == "CANCELLED":
        raise PermissionError(APPROVAL_REVOKED)
    if approval["status"] != "APPROVED":
        raise PermissionError(APPROVAL_NOT_APPROVED)
    if approval.get("is_expired"):
        raise PermissionError(APPROVAL_EXPIRED)
    if str(request.get("status")) in NON_ROUTABLE_REQUEST_STATUSES:
        raise PermissionError(REQUEST_NOT_ROUTABLE)
    if str(request.get("project_status") or "").upper() != "ACTIVE":
        raise PermissionError(PROJECT_NOT_ACTIVE)
    if route.surface != "TASK_LOOP" and approval.get("consumed_by_loop_id") is not None:
        raise PermissionError(APPROVAL_CONSUMED)
    subject = load_bound_subject(approval["subject_kind"], approval["subject_json"], approval["proposal_hash"])
    bound_approval = request.get("approval_id")
    if bound_approval is not None and str(bound_approval) != route.approval_id:
        raise PermissionError(APPROVAL_REQUEST_MISMATCH)
    code = match_route(
        subject,
        project_id=project_id,
        request_id=request_id,
        surface=route.surface,
        step_sequence=route.step_sequence,
        capability_id=route.capability_id,
        command_id=route.command_id,
        risk_level=route.risk_level,
    )
    if code is not None:
        raise PermissionError(code)
    operation = find_operation(
        subject, step_sequence=route.step_sequence, capability_id=route.capability_id, command_id=route.command_id
    )
    if operation is None:  # pragma: no cover - match_route already refused this route
        raise PermissionError(APPROVAL_SCOPE_MISMATCH)
    if subject.scope_version_ref is not None and not scope_version_is_current(
        subject, scope_authority.read_current_scope_version(settings, project_id)
    ):
        raise PermissionError(APPROVAL_SCOPE_VERSION_STALE)
    return subject, operation


def _assert_ready(
    session: Session, request_id: str, route: RouteRequest, *, settings: Any = None
) -> RouteAuthorization:
    request = session.execute(
        text(
            """
            SELECT cwr.*, p.root_path, p.status AS project_status
            FROM control_work_requests cwr
            JOIN projects p ON p.id = cwr.project_id
            WHERE cwr.id = CAST(:request_id AS uuid)
            FOR UPDATE
            """
        ),
        {"request_id": request_id},
    ).mappings().one()
    approval = session.execute(
        text(
            "SELECT *, (expires_at IS NOT NULL AND expires_at <= now()) AS is_expired "
            "FROM control_approvals WHERE id = CAST(:approval_id AS uuid) FOR UPDATE"
        ),
        {"approval_id": route.approval_id},
    ).mappings().first()
    project_id = str(request["project_id"])
    if approval is None:
        _refuse(session, APPROVAL_REF_NOT_FOUND, request_id=request_id, route=route,
                project_id=project_id, subject_hash=None)
    try:
        subject, operation = _authorize_subject(
            dict(approval), dict(request), request_id=request_id, route=route, settings=settings
        )
    except PermissionError as exc:
        _refuse(session, str(exc), request_id=request_id, route=route, project_id=project_id,
                subject_hash=str(approval["proposal_hash"]))
    if route.surface != "TASK_LOOP" and _direct_operation_already_routed(session, route):
        _refuse(session, APPROVAL_CONSUMED, request_id=request_id, route=route, project_id=project_id,
                subject_hash=str(approval["proposal_hash"]))
    if route.capability_id not in capability_registry():
        raise PermissionError("capability mismatch")
    # The busy check runs after every binding check, so a denied route reports its own code.
    expire_overdue_jobs(session, project_id)
    active: Any = session.execute(
        text(
            """
            SELECT count(*)
            FROM worker_jobs
            WHERE project_id = CAST(:project_id AS uuid)
              AND status IN ('ROUTED', 'QUEUED', 'RUNNING', 'VALIDATING')
            """
        ),
        {"project_id": project_id},
    ).scalar_one()
    if int(active) > 0:
        raise PermissionError("BLOCKED_PROJECT_BUSY")
    return RouteAuthorization(request=dict(request), subject=subject, operation=operation)


def _direct_operation_already_routed(session: Session, route: RouteRequest) -> bool:
    """A direct (non-loop) route uses each approved operation once; a replay of the same key is idempotent."""
    routed = session.execute(
        text(
            """
            SELECT 1 FROM worker_jobs
            WHERE approval_id = CAST(:approval_id AS uuid)
              AND capability_id = :capability_id
              AND route_payload->>'command_id' IS NOT DISTINCT FROM :command_id
              AND idempotency_key <> :idempotency_key
            LIMIT 1
            """
        ),
        {"approval_id": route.approval_id, "capability_id": route.capability_id.value,
         "command_id": route.command_id, "idempotency_key": route.idempotency_key},
    ).first()
    return routed is not None


def _idempotent_job(session: Session, request_id: str, route: RouteRequest) -> dict[str, Any] | None:
    """Return an existing job only when it was routed under the same approval and operation.

    The same key under a different approval, capability or command is never a replay. It falls through to the full
    approval-binding check, which refuses it with its own code and an audited ROUTE_REFUSED record (RC2 D1); the
    (request_id, idempotency_key) unique constraint backs that up. It is deliberately not short-circuited into a
    generic conflict here, which would hide the authority's refusal and its audit trail.
    """
    existing = session.execute(
        text(
            """
            SELECT * FROM worker_jobs
            WHERE request_id = CAST(:request_id AS uuid)
              AND idempotency_key = :idempotency_key
            """
        ),
        {"request_id": request_id, "idempotency_key": route.idempotency_key},
    ).mappings().first()
    if existing is None:
        return None
    payload = existing["route_payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    same_route = (
        str(existing["approval_id"]) == route.approval_id
        and str(existing["capability_id"]) == route.capability_id.value
        and isinstance(payload, dict)
        and payload.get("command_id") == route.command_id
    )
    return dict(existing) if same_route else None


def route_work_request(
    session: Session,
    *,
    request_id: str,
    route: RouteRequest,
    settings: Any,
    artifact_root: Path,
    defer_model_execution: bool = False,
) -> dict[str, Any]:
    """``_route_work_request`` traced under the caller's operation as the ``worker`` component (OP-001)."""
    with operation_scope("worker"):
        routed = _route_work_request(session, request_id=request_id, route=route, settings=settings,
                                     artifact_root=artifact_root, defer_model_execution=defer_model_execution)
        job = routed["job"]
        _LOG.info("worker.job.routed", outcome="completed", job_id=str(job["id"]), worker_type=job["worker_type"],
                  job_status=job["status"], idempotent=routed.get("routing", {}).get("status") == "idempotent")
        return routed


def _route_work_request(
    session: Session,
    *,
    request_id: str,
    route: RouteRequest,
    settings: Any,
    artifact_root: Path,
    defer_model_execution: bool = False,
) -> dict[str, Any]:
    """Route one approved request. With ``defer_model_execution`` a local-model job is left ROUTED for
    ``execute_routed_model_job`` after the caller commits, so no lock is held during the model call (RC2 SEC-9)."""
    existing = _idempotent_job(session, request_id, route)
    if existing is not None:
        return {"job": existing, "routing": {"status": "idempotent"}}

    authorization = _assert_ready(session, request_id, route, settings=settings)
    request = authorization.request
    project_id = str(request["project_id"])
    arranged = device_jobs.candidates(session, discover_workers(settings, project_id=project_id), settings,
                                      project_id=project_id, request_id=request_id, approval_id=route.approval_id,
                                      body=str(request.get("body") or ""), sequence=route.step_sequence)
    workers = arranged.workers
    # Only worker types the approval names are candidates; an unapproved (cloud) worker never is.
    decision = select_worker(
        workers,
        capability_id=route.capability_id,
        risk_level=route.risk_level,
        allowed_worker_types=frozenset(authorization.subject.actor.worker_types),
    )
    if arranged.explanation:
        decision = replace(decision, explanation=f"{decision.explanation} {arranged.explanation}")
    if decision.selected_worker_id is None:
        session.execute(
            text("UPDATE control_work_requests SET status = 'BLOCKED', updated_at = now() WHERE id = CAST(:id AS uuid)"),
            {"id": request_id},
        )
        raise PermissionError(device_jobs.refusal(decision) or decision.error_code
                              or ErrorCode.NO_ELIGIBLE_WORKER.value)

    worker = workers[decision.selected_worker_id]
    if worker.availability != WorkerAvailability.AVAILABLE:
        raise PermissionError(ErrorCode.WORKER_UNAVAILABLE.value)
    if not _has_executor(worker.worker_type, route):
        # Nothing would ever run the job: refuse before any job, context packet or handoff exists.
        _refuse(session, ROUTE_HAS_NO_EXECUTOR, request_id=request_id, route=route, project_id=project_id,
                subject_hash=subject_hash(authorization.subject))

    question = task_query(route.context_query, request.get("body"))
    related = related_to(str(request["project_id"]), question)
    context = context_packet.assemble_context_packet(
        session,
        request=RetrievalRequest(
            project_id=str(request["project_id"]),
            query=question,
            purpose="worker-job",
            max_tokens=min(worker.max_context_tokens, 2400),
            related=related.ids,
        ),
        request_id=request_id,
    )
    packet_id = context["context_packet"]["packet_id"]
    timeout = (route.timeout_seconds or capability_registry()[route.capability_id].default_timeout) \
        + device_jobs.extra_seconds(settings, worker.worker_id)
    row = session.execute(
        text(
            """
            INSERT INTO worker_jobs(
              request_id, project_id, worker_id, worker_type, status, capability_id,
              context_packet_id, approval_id, working_directory, isolation_type,
              attempt_number, timeout_seconds, routing_explanation, idempotency_key, route_payload
            )
            VALUES (
              CAST(:request_id AS uuid), CAST(:project_id AS uuid), :worker_id, :worker_type,
              'ROUTED', :capability_id, CAST(:context_packet_id AS uuid), CAST(:approval_id AS uuid),
              :working_directory, :isolation_type, 1, :timeout_seconds, :routing_explanation,
              :idempotency_key, CAST(:route_payload AS jsonb)
            )
            RETURNING *
            """
        ),
        {
            "request_id": request_id,
            "project_id": str(request["project_id"]),
            "worker_id": worker.worker_id,
            "worker_type": worker.worker_type.value,
            "capability_id": route.capability_id.value,
            "context_packet_id": packet_id,
            "approval_id": route.approval_id,
            "working_directory": str(Path(str(request.get("root_path", "."))).resolve()),
            "isolation_type": "GIT_WORKTREE" if capability_registry()[route.capability_id].requires_isolation else "READ_ONLY",
            "timeout_seconds": timeout,
            "routing_explanation": decision.explanation,
            "idempotency_key": route.idempotency_key,
            "route_payload": route.model_dump_json(),
        },
    ).mappings().one()
    job = dict(row)
    job_id = str(job["id"])
    _event(session, job_id, str(job["project_id"]), "JOB_CREATED",
           {"request_id": request_id, "memory_search": {"mode": related.mode, "reason": related.reason}})
    _event(session, job_id, str(job["project_id"]), "ROUTING_STARTED", {"capability": route.capability_id.value})
    _event(session, job_id, str(job["project_id"]), "WORKER_SELECTED", {"worker_id": worker.worker_id})
    handoff = build_handoff(
        job_id=job_id,
        project_id=str(job["project_id"]),
        request={"title": request["title"], "body": request["body"]},
        context_packet=context,
        allowed_actions=route.allowed_actions,
        prohibited_actions=route.prohibited_actions,
        allowed_paths=route.allowed_paths,
        validation_commands=[route.command_id] if route.command_id else [],
    )
    handoff_dir = artifact_root / "worker_jobs" / job_id
    handoff_json, handoff_md = write_handoff_artifacts(handoff, handoff_dir)
    manifest_path = handoff_dir / "result_manifest.json"
    manifest_path.write_text(
        stable_json(
            {
                "job_id": job_id,
                "status": JobStatus.ROUTED.value,
                "worker_id": worker.worker_id,
                "artifacts": [handoff_json.as_posix(), handoff_md.as_posix()],
                "error_code": None,
            }
        ),
        encoding="utf-8",
    )
    session.execute(
        text(
            """
            INSERT INTO worker_job_artifacts(job_id, project_id, artifact_type, path, sha256)
            VALUES
              (CAST(:job_id AS uuid), CAST(:project_id AS uuid), 'handoff_json', :json_path, :json_hash),
              (CAST(:job_id AS uuid), CAST(:project_id AS uuid), 'result_manifest', :manifest_path,
               :manifest_hash)
            """
        ),
        {
            "job_id": job_id,
            "project_id": str(job["project_id"]),
            "json_path": handoff_json.as_posix(),
            "json_hash": hashlib.sha256(handoff_json.read_bytes()).hexdigest(),
            "manifest_path": manifest_path.as_posix(),
            "manifest_hash": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        },
    )
    _event(session, job_id, str(job["project_id"]), "CONTEXT_MATERIALIZED", {"packet_id": packet_id})
    _event(session, job_id, str(job["project_id"]), "ARTIFACT_REGISTERED", {"path": handoff_json.as_posix()})
    step_inputs.prepare_inputs(session, settings, job=job, body=str(request["body"]), sequence=route.step_sequence,
                               folder=handoff_dir)
    final_job = _execute_deterministic_if_requested(
        session,
        job=job,
        command_id=route.command_id,
        project_root=Path(str(request["root_path"])).resolve(),
        artifact_dir=handoff_dir,
        timeout_seconds=timeout,
    )
    # A device is never called here, with the caller's transaction open: its job stays ROUTED for the deferred call.
    if worker.worker_type == WorkerType.OLLAMA and not defer_model_execution and not device_jobs.is_device_job(job):
        final_job = _execute_model_if_requested(
            session,
            job=final_job,
            handoff_path=handoff_json,
            artifact_dir=handoff_dir,
            settings=settings,
            timeout_seconds=timeout,
        )
    session.execute(
        text(
            """
            UPDATE control_work_requests
            SET status = 'ROUTED',
                approval_id = CAST(:approval_id AS uuid),
                capability_id = :capability_id,
                risk_level = :risk_level,
                context_packet_id = CAST(:context_packet_id AS uuid),
                updated_at = now()
            WHERE id = CAST(:request_id AS uuid)
            """
        ),
        {
            "request_id": request_id,
            "approval_id": route.approval_id,
            "capability_id": route.capability_id.value,
            "risk_level": route.risk_level.value,
            "context_packet_id": packet_id,
        },
    )
    return {"job": final_job, "routing": decision.__dict__, "handoff_path": handoff_json.as_posix()}


def _has_executor(worker_type: WorkerType, route: RouteRequest) -> bool:
    """Whether this process runs a job of ``worker_type`` for ``route`` (RC2 EXEC-1).

    A deterministic tool runs only a registered command; a local Ollama model runs through the model executor.
    Codex and Claude Code runtimes have no executor here.
    """
    if worker_type == WorkerType.DETERMINISTIC_TOOL:
        return route.command_id is not None
    return worker_type == WorkerType.OLLAMA


def _execute_deterministic_if_requested(
    session: Session,
    *,
    job: dict[str, Any],
    command_id: str | None,
    project_root: Path,
    artifact_dir: Path,
    timeout_seconds: int,
) -> dict[str, Any]:
    if job["worker_type"] != WorkerType.DETERMINISTIC_TOOL.value or command_id is None:
        return job
    job_id = str(job["id"])
    project_id = str(job["project_id"])
    _event(session, job_id, project_id, "JOB_STARTED", {"command_id": command_id})
    session.execute(
        text("UPDATE worker_jobs SET status = 'RUNNING', started_at = now() WHERE id = CAST(:id AS uuid)"),
        {"id": job_id},
    )
    result = run_registered_command(
        CommandInvocation(
            command_id=command_id,
            working_directory=project_root,
            environment={"PADOS_RUNTIME_MODE": "native", "PYTHONPATH": str(project_root / "src")},
            timeout_seconds=timeout_seconds,
            job_folder=artifact_dir,
        ),
        project_root=project_root,
    )
    if result["status"] == "SUCCEEDED" and (problem := step_inputs.register_outputs(
            session, job=job, command=command_id, evidence=str(result.get("stderr", "")), folder=artifact_dir)):
        result = {**result, "status": "FAILED", "error_code": problem}
    stdout_path = artifact_dir / "stdout.txt"
    stderr_path = artifact_dir / "stderr.txt"
    stdout_path.write_text(str(result.get("stdout", "")), encoding="utf-8")
    stderr_path.write_text(str(result.get("stderr", "")), encoding="utf-8")
    session.execute(
        text(
            """
            INSERT INTO worker_job_artifacts(job_id, project_id, artifact_type, path, sha256)
            VALUES
              (CAST(:job_id AS uuid), CAST(:project_id AS uuid), 'stdout', :stdout_path, :stdout_hash),
              (CAST(:job_id AS uuid), CAST(:project_id AS uuid), 'stderr', :stderr_path, :stderr_hash)
            """
        ),
        {
            "job_id": job_id,
            "project_id": project_id,
            "stdout_path": stdout_path.as_posix(),
            "stdout_hash": hashlib.sha256(stdout_path.read_bytes()).hexdigest(),
            "stderr_path": stderr_path.as_posix(),
            "stderr_hash": hashlib.sha256(stderr_path.read_bytes()).hexdigest(),
        },
    )
    _event(session, job_id, project_id, "PROCESS_STARTED", {"command_id": command_id})
    _event(
        session,
        job_id,
        project_id,
        "OUTPUT_CAPTURED",
        {"stdout": stdout_path.as_posix(), "stderr": stderr_path.as_posix()},
    )
    status = str(result["status"])
    validation_status = "PASSED" if status == "SUCCEEDED" else "FAILED"
    event_type = "JOB_SUCCEEDED" if status == "SUCCEEDED" else "JOB_FAILED"
    if status == "TIMED_OUT":
        event_type = "JOB_TIMED_OUT"
    row = session.execute(
        text(
            """
            UPDATE worker_jobs
            SET status = :status,
                completed_at = now(),
                exit_code = :exit_code,
                result_summary = :summary,
                error_code = :error_code,
                validation_status = :validation_status,
                usage_metadata = CAST(:usage_metadata AS jsonb)
            WHERE id = CAST(:id AS uuid)
            RETURNING *
            """
        ),
        {
            "id": job_id,
            "status": status,
            "exit_code": result.get("exit_code"),
            "summary": f"registered command {command_id} completed with {status}",
            "error_code": result.get("error_code"),
            "validation_status": validation_status,
            "usage_metadata": json.dumps({"provider": "deterministic", "usage_status": "UNKNOWN"}),
        },
    ).mappings().one()
    _event(session, job_id, project_id, "VALIDATION_STARTED", {"policy": command_id})
    _event(
        session,
        job_id,
        project_id,
        "VALIDATION_PASSED" if validation_status == "PASSED" else "VALIDATION_FAILED",
        {"exit_code": result.get("exit_code")},
    )
    _event(session, job_id, project_id, event_type, {"status": status})
    return dict(row)


def _execution_intent_for_capability(capability_id: str) -> ExecutionIntent | None:
    if capability_id == "SUMMARIZE":
        return ExecutionIntent.TEXT_SUMMARY
    if capability_id == "CLASSIFY_REQUEST":
        return ExecutionIntent.STRUCTURED_OUTPUT
    return None


MAX_REQUEST_TEXT_CHARS = 2_000  # the limit at capture (control.work_request_capture)


def _model_stdout_contract(model_text: str) -> dict[str, Any]:
    return {
        "result_summary": model_text[:8000],
        "changed_files": [],
        "validation_results": [],
        "remaining_risks": [],
    }


def _captured_request_text(handoff: Mapping[str, Any]) -> str:
    """What the person wrote in the approved request (the body holds it next to its captured TaskEnvelope)."""
    try:
        body = json.loads(str(handoff.get("request", {}).get("body") or ""))
    except ValueError:
        return ""
    value = body.get("request_text") if isinstance(body, dict) else None
    return value[:MAX_REQUEST_TEXT_CHARS] if isinstance(value, str) else ""


def _model_window(provider: Any) -> ModelWindow:
    if isinstance(own := getattr(provider, "window", None), ModelWindow):
        return own
    execution = getattr(getattr(provider, "bound", None), "execution", None)
    context, output = getattr(execution, "context_window", None), getattr(execution, "max_output_tokens", None)
    if context is None or output is None:  # a binding that does not state its window gets the cautious default
        return ModelWindow()
    return ModelWindow(int(context), int(output))


def _route_payload(job: Mapping[str, Any]) -> dict[str, Any]:
    payload = job.get("route_payload") or {}
    return dict(json.loads(payload) if isinstance(payload, str) else payload)


def _approved_text(handoff: Mapping[str, Any], job: Mapping[str, Any], folder: Path) -> tuple[str, str]:
    """The objective and the request text with its documents. The objective of a plan step is its approved title."""
    objective = str(_route_payload(job).get("context_query") or handoff.get("request", {}).get("title", ""))
    if request_text := model_material(folder, _captured_request_text(handoff)):
        assert_memory_content(request_text, field_name="worker_model_prompt")
    return objective, request_text


def _device_prompt(handoff_path: Path, job: Mapping[str, Any], window: ModelWindow | None = None) -> ModelPrompt:
    """What leaves this computer. Nothing of the context packet is read here, so nothing of it can be sent."""
    handoff = json.loads(handoff_path.read_text(encoding="utf-8"))
    objective, request_text = _approved_text(handoff, job, handoff_path.parent)
    if _route_payload(job).get("surface") != "TASK_LOOP":  # free words of a direct route; the approval shows the title
        objective = str(handoff.get("request", {}).get("title", ""))
    prompt = build_device_prompt(objective=objective, request_text=request_text, window=window or ModelWindow())
    assert_no_secret(prompt.text, field_name="worker_model_prompt")
    return prompt


def _model_prompt(handoff_path: Path, job: Mapping[str, Any], window: ModelWindow | None = None) -> ModelPrompt:
    handoff = json.loads(handoff_path.read_text(encoding="utf-8"))
    objective, request_text = _approved_text(handoff, job, handoff_path.parent)
    context = {
        "success_criteria": handoff.get("success_criteria", ""),
        "relevant_facts": handoff.get("relevant_facts", []),
        "locked_decisions": handoff.get("locked_decisions", []),
        "recent_failures": handoff.get("recent_failures", []),
        "constraints": handoff.get("constraints", []),
    }
    pictures = step_inputs.step_pictures(handoff_path)
    prompt = build_model_prompt(objective=objective, context=context, request_text=request_text,
                                window=step_inputs.room_beside(window or ModelWindow(), pictures),
                                pictures=bool(pictures))
    assert_no_secret(prompt.text, field_name="worker_model_prompt")
    return prompt


def _model_response_schema(provider: Any) -> dict[str, Any] | None:
    bound = getattr(provider, "bound", None)
    execution = getattr(bound, "execution", None)
    if getattr(execution, "output_constraint", None) != OutputConstraint.JSON_SCHEMA:
        return None
    return {
        "type": "object",
        "properties": {"result_summary": {"type": "string"}},
        "required": ["result_summary"],
        "additionalProperties": False,
    }


def _output_contract_problem(provider: Any, model_text: str) -> str | None:
    """Why the text is not usable output, or None. A constrained call is checked here and not trusted to the runtime."""
    if not model_text.strip():
        return "Model returned empty text."
    if _model_response_schema(provider) is None:
        return None
    try:
        answer = json.loads(model_text)
    except ValueError:
        return "Model output is not JSON."
    if not isinstance(answer, dict) or set(answer) != {"result_summary"} \
            or not isinstance(answer["result_summary"], str) or not answer["result_summary"].strip():
        return "Model output does not match the required schema."
    return None


async def _chat_once(provider: Any, prompt: str, response_schema: dict[str, Any] | None, timeout: int) -> str:
    call = provider.chat(prompt, response_schema=response_schema)
    return await asyncio.wait_for(_until_stopped(call) if is_watched() else call, timeout=max(1, timeout))


async def _until_stopped(call: Coroutine[Any, Any, str]) -> str:
    """The answer, unless somebody stops the step first; cancelling the call makes the provider hang up."""
    task = asyncio.ensure_future(call)
    try:
        while not (await asyncio.wait({task}, timeout=POLL_SECONDS))[0]:
            raise_if_stopped()
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.wait({task})


def _run_model_chat(provider: Any, prompt: str, timeout: int) -> str:
    response_schema = _model_response_schema(provider)
    coroutine = _chat_once(provider, prompt, response_schema, timeout)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pados-model-call")
    future = executor.submit(asyncio.run, coroutine)
    try:
        return future.result(timeout=timeout + 1)
    except FutureTimeout:
        future.cancel()
        raise TimeoutError from None
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


_USAGE_OUTCOMES = {"SUCCEEDED": "SUCCEEDED", "TIMED_OUT": "TIMED_OUT", "CANCELLED": "CANCELLED"}


def _finish_model_job(
    session: Session,
    *,
    job: Mapping[str, Any],
    status: str,
    error_code: str | None,
    validation_status: str,
    usage_metadata: dict[str, Any],
    result_summary: str,
    stdout_path: Path | None = None,
    require_running: bool = False,
) -> dict[str, Any]:
    """Persist a terminal model result. With ``require_running`` (the deferred path) a job that expired or was
    cancelled while the model ran keeps its state, and the late result is not recorded."""
    job_id = str(job["id"])
    project_id = str(job["project_id"])
    row = session.execute(
        text(
            """
            UPDATE worker_jobs
            SET status = :status, error_code = :error_code, validation_status = :validation_status,
                result_summary = :summary, usage_metadata = CAST(:usage_metadata AS jsonb), completed_at = now()
            WHERE id = CAST(:job_id AS uuid) AND (NOT :require_running OR status = 'RUNNING')
            RETURNING *
            """
        ),
        {
            "job_id": job_id,
            "status": status,
            "error_code": error_code,
            "validation_status": validation_status,
            "summary": result_summary[:8000],
            "usage_metadata": json.dumps(usage_metadata, sort_keys=True),
            "require_running": require_running,
        },
    ).mappings().first()
    if row is None:
        return get_job(session, job_id)
    record_measured_call(session, usage_metadata.get("measured_execution"), project_id=project_id,
                         purpose=str(job["capability_id"])[:40], outcome=_USAGE_OUTCOMES.get(status, "FAILED"),
                         error_code=error_code, worker_job_id=job_id)
    if stdout_path is not None:
        session.execute(
            text(
                """
                INSERT INTO worker_job_artifacts(job_id, project_id, artifact_type, path, sha256)
                VALUES (CAST(:job_id AS uuid), CAST(:project_id AS uuid), 'stdout', :path, :sha256)
                """
            ),
            {
                "job_id": job_id,
                "project_id": project_id,
                "path": stdout_path.as_posix(),
                "sha256": hashlib.sha256(stdout_path.read_bytes()).hexdigest(),
            },
        )
        _event(session, job_id, project_id, "OUTPUT_CAPTURED", {"stdout": stdout_path.as_posix()})
    event_type = {
        "SUCCEEDED": "JOB_SUCCEEDED",
        "TIMED_OUT": "JOB_TIMED_OUT",
        "BLOCKED": "JOB_BLOCKED",
    }.get(status, "JOB_FAILED")
    if validation_status in {"PASSED", "FAILED"}:
        _event(
            session,
            job_id,
            project_id,
            "VALIDATION_PASSED" if validation_status == "PASSED" else "VALIDATION_FAILED",
            {"error_code": error_code},
        )
    _event(session, job_id, project_id, event_type, {"status": status, "error_code": error_code})
    return dict(row)


def _execute_model_if_requested(
    session: Session,
    *,
    job: dict[str, Any],
    handoff_path: Path,
    artifact_dir: Path,
    settings: Any,
    timeout_seconds: int,
) -> dict[str, Any]:
    """Contain executor failures so they cannot abort the scheduler's transaction."""
    try:
        return _execute_model_once(
            session,
            job=job,
            handoff_path=handoff_path,
            artifact_dir=artifact_dir,
            settings=settings,
            timeout_seconds=timeout_seconds,
        )
    except Exception as exc:  # noqa: BLE001 - persist a bounded failure instead of propagating
        failed = dict(job)
        code = str(getattr(exc, "code", "MODEL_EXECUTOR_FAILED"))
        failed.update(
            status="FAILED",
            error_code=code,
            validation_status="FAILED",
            completed_at=None,
            usage_metadata={"measured_execution": None},
        )
        try:
            row = session.execute(
                text(
                    """
                    UPDATE worker_jobs
                    SET status = 'FAILED', error_code = :code, validation_status = 'FAILED',
                        result_summary = 'Measured model executor failed.',
                        usage_metadata = '{"measured_execution": null}'::jsonb, completed_at = now()
                    WHERE id = CAST(:id AS uuid)
                    RETURNING *
                    """
                ),
                {"id": str(job["id"]), "code": code},
            ).mappings().first()
            if row is not None:
                failed = dict(row)
                _event(session, str(job["id"]), str(job["project_id"]), "JOB_FAILED", {"error_code": code})
        except Exception:  # noqa: BLE001 - a failed database transaction cannot be repaired here
            pass
        return failed


@dataclass(frozen=True)
class _ModelCall:
    provider: Any
    intent: ExecutionIntent
    timeout: int


def _plan_model_call(
    job: Mapping[str, Any], *, settings: Any, timeout_seconds: int, handoff_path: Path
) -> _ModelCall | dict[str, Any]:
    """Resolve the measured provider for a model job: a call to make, or the terminal result to persist."""
    intent = _execution_intent_for_capability(str(job["capability_id"]))
    if intent is None:
        return {
            "status": "BLOCKED",
            "error_code": "MODEL_CAPABILITY_NOT_EXECUTABLE",
            "validation_status": "FAILED",
            "usage_metadata": {
                "measured_execution_refusal": {"code": "MODEL_CAPABILITY_NOT_EXECUTABLE", "reasons": []}
            },
            "result_summary": "Model capability is not executable.",
        }
    timeout = min(int(job["timeout_seconds"]), int(settings.local_inference_timeout_seconds), timeout_seconds)
    try:
        if device_jobs.is_device_job(job):
            device, timeout = device_jobs.device_call(settings, job, handoff_path.parent)
            return _ModelCall(provider=device, intent=intent, timeout=timeout)
        project_id, shown = str(job["project_id"]), step_inputs.step_pictures(handoff_path)
        provider = build_chat_provider(settings, intent=intent, project_id=project_id, pictures=shown) if shown \
            else build_chat_provider(settings, intent=intent, project_id=project_id)
    except ExecutionBindingRefused as exc:
        return {
            "status": "BLOCKED",
            "error_code": exc.refusal.code,
            "validation_status": "FAILED",
            "usage_metadata": {"measured_execution_refusal": {"code": exc.refusal.code,
                                                              "reasons": list(exc.refusal.reasons)}},
            "result_summary": "Measured execution binding refused.",
        }
    except Exception as exc:  # noqa: BLE001 - model execution never aborts the loop transaction
        return {
            "status": "FAILED",
            "error_code": str(getattr(exc, "code", "MODEL_PROVIDER_INITIALIZATION_FAILED")),
            "validation_status": "FAILED",
            "usage_metadata": {"measured_execution": None},
            "result_summary": "Measured provider initialization failed.",
        }
    if isinstance(provider, MeasuredChatProvider):
        provider.bound = replace(provider.bound, timeout_seconds=timeout)
    return _ModelCall(provider=provider, intent=intent, timeout=timeout)


def _call_model(call: _ModelCall, *, job: Mapping[str, Any], handoff_path: Path, artifact_dir: Path) -> dict[str, Any]:
    """Make the one bounded model call; touches no database. Returns the terminal result to persist."""
    provider = call.provider
    try:
        # OP-004: the job keeps its own timeout; a caller's remaining budget can only shorten it. The provider takes
        # whole seconds, so less than one second left is refused rather than rounded past the budget.
        timeout = int(capped_timeout(call.timeout))
        if timeout < 1:
            raise DeadlineExceeded()
    except DeadlineExceeded:
        METRICS.inc("pados_deadline_exceeded_total", {"component": "worker"})
        return {"status": "TIMED_OUT", "error_code": "PARENT_DEADLINE_EXCEEDED", "validation_status": "FAILED",
                "usage_metadata": {"measured_execution": None},
                "result_summary": "The caller's deadline had passed; the model was not called."}
    try:
        write = _device_prompt if device_jobs.is_device_job(job) else _model_prompt
        prompt = write(handoff_path, job, _model_window(provider))
        model_text = _run_model_chat(provider, prompt.text, timeout)
        evidence = {"measured_execution": getattr(provider, "last_evidence", None)}
        if (limited := prompt.record()) is not None:
            evidence["prompt_budget"] = limited
        if prompt.memories:
            evidence["memories_used"] = list(prompt.memories)
        stdout_path = artifact_dir / "stdout.txt"
        stdout_path.write_text(stable_json(_model_stdout_contract(str(model_text))), encoding="utf-8")
        if problem := _output_contract_problem(provider, str(model_text)):
            return {"status": "FAILED", "error_code": "OUTPUT_CONTRACT_FAILED", "validation_status": "FAILED",
                    "usage_metadata": evidence, "result_summary": problem,
                    "stdout_path": stdout_path}
        return {"status": "SUCCEEDED", "error_code": None, "validation_status": "PASSED",
                "usage_metadata": evidence, "result_summary": str(model_text), "stdout_path": stdout_path}
    except StepStopped:
        raise
    except (TimeoutError, asyncio.TimeoutError, FutureTimeout):
        return {"status": "TIMED_OUT", "error_code": "TIMED_OUT", "validation_status": "FAILED",
                "usage_metadata": {"measured_execution": getattr(provider, "last_evidence", None)},
                "result_summary": "Measured model call timed out."}
    except ExecutionBindingRefused as exc:
        return {"status": "FAILED", "error_code": exc.refusal.code, "validation_status": "FAILED",
                "usage_metadata": {"measured_execution": getattr(provider, "last_evidence", None)},
                "result_summary": "Measured model call refused during execution."}
    except Exception as exc:  # noqa: BLE001 - provider errors become terminal job evidence
        return {"status": "FAILED", "error_code": str(getattr(exc, "code", "MODEL_PROVIDER_FAILED")),
                "validation_status": "FAILED",
                "usage_metadata": {"measured_execution": getattr(provider, "last_evidence", None)},
                "result_summary": "Measured model call failed."}


def _execute_model_once(
    session: Session,
    *,
    job: dict[str, Any],
    handoff_path: Path,
    artifact_dir: Path,
    settings: Any,
    timeout_seconds: int,
) -> dict[str, Any]:
    """Run one measured local-model call inside the caller's transaction and persist its bounded result."""
    if job.get("worker_type") != WorkerType.OLLAMA.value:
        return job
    planned = _plan_model_call(job, settings=settings, timeout_seconds=timeout_seconds, handoff_path=handoff_path)
    if isinstance(planned, dict):
        return _finish_model_job(session, job=job, **planned)
    _event(session, str(job["id"]), str(job["project_id"]), "JOB_STARTED", {"intent": planned.intent.value})
    session.execute(
        text("UPDATE worker_jobs SET status = 'RUNNING', started_at = now() WHERE id = CAST(:id AS uuid)"),
        {"id": str(job["id"])},
    )
    outcome = _call_model(planned, job=job, handoff_path=handoff_path, artifact_dir=artifact_dir)
    return _finish_model_job(session, job=job, **outcome)


def execute_routed_model_job(settings: Any, job_id: str, *, session_factory: Any = None,
                             fence: Callable[[Session], str | None] | None = None) -> dict[str, Any]:
    """``_execute_routed_model_job`` traced under the caller's operation for this job (OP-001)."""
    with operation_scope("worker", job_id=job_id):
        result = _execute_routed_model_job(settings, job_id, session_factory=session_factory, fence=fence)
        _LOG.info("worker.model_job.finished", job_status=result.get("status"), error_code=result.get("error_code"))
        return result


def _execute_routed_model_job(settings: Any, job_id: str, *, session_factory: Any = None,
                              fence: Callable[[Session], str | None] | None = None) -> dict[str, Any]:
    """Run one ROUTED local-model job with no database transaction or row lock held during the call (RC2 SEC-9).

    1. A short transaction claims the job (ROUTED -> RUNNING); only one caller can win the claim.
    2. The provider is resolved and the model is called with no session open.
    3. A short transaction records the result only if the job is still RUNNING. A job that expired or was cancelled
       meanwhile keeps its state.
    A crash between the steps leaves a RUNNING job that ``expire_overdue_jobs`` times out; a repeated call is a no-op.

    ``fence`` (OP-004) is the caller's lease check, run inside the claim transaction and again inside the transaction
    that records the result; it returns an error code when the caller no longer holds the work. A caller fenced before
    the claim leaves the job ROUTED for the current holder and never calls the model. A caller fenced after the call
    writes no result: the job goes back from its own RUNNING claim to ROUTED (a ``JOB_QUEUED`` event with
    ``result_discarded`` and the reason), the model
    output is neither recorded nor kept on disk, and the current holder runs the job again under the usual deadline
    and approval checks. A fenced caller never writes a terminal state onto work it no longer holds.
    """
    from pados.db import session_scope

    scope = session_factory or session_scope
    with scope(settings) as session:
        if fence is not None and fence(session) is not None:
            return get_job(session, job_id)
        refused = _deferred_claim_refusal(session, job_id)
        if refused is not None:
            return refused
        claimed = session.execute(
            text(
                """
                UPDATE worker_jobs SET status = 'RUNNING', started_at = now()
                WHERE id = CAST(:id AS uuid) AND status = 'ROUTED' AND worker_type = :worker_type
                RETURNING *
                """
            ),
            {"id": job_id, "worker_type": WorkerType.OLLAMA.value},
        ).mappings().first()
        if claimed is None:
            return get_job(session, job_id)
        job = dict(claimed)
        handoff = session.execute(
            text(
                "SELECT path FROM worker_job_artifacts WHERE job_id = CAST(:id AS uuid) "
                "AND artifact_type = 'handoff_json' ORDER BY created_at LIMIT 1"
            ),
            {"id": job_id},
        ).scalar_one()
        _event(session, job_id, str(job["project_id"]), "JOB_STARTED", {"deferred": True})
    handoff_path = Path(str(handoff))
    planned = _plan_model_call(job, settings=settings, timeout_seconds=int(job["timeout_seconds"]),
                               handoff_path=handoff_path)
    try:
        outcome = planned if isinstance(planned, dict) else _call_model(
            planned, job=job, handoff_path=handoff_path, artifact_dir=handoff_path.parent
        )
    except StepStopped as stopped:  # a cancelled job keeps its state; one the stopping server ran is queued again
        with scope(settings) as session:
            release_claim(session, job, stopped.code)
        raise
    try:
        recorded, kept = _record_outcome(scope, settings, job, outcome, fence)
    except DataError:  # the database refuses the text itself: the job ends with a code instead of staying RUNNING
        recorded, kept = _record_outcome(scope, settings, job, _NOT_STORABLE, fence)
    stdout_path = outcome.get("stdout_path")
    if isinstance(stdout_path, Path) and not kept:
        stdout_path.unlink(missing_ok=True)  # an unrecorded late result must not look like evidence later
    if kept and isinstance(planned, _ModelCall):
        device_jobs.answer_recorded(planned.provider)
    return recorded


_NOT_STORABLE: dict[str, Any] = {
    "status": "FAILED", "error_code": "MODEL_RESULT_NOT_STORABLE", "validation_status": "FAILED",
    "usage_metadata": {"measured_execution": None}, "result_summary": "The model's result cannot be stored."}


def _record_outcome(scope: Any, settings: Any, job: Mapping[str, Any], outcome: Mapping[str, Any],
                    fence: Callable[[Session], str | None] | None) -> tuple[dict[str, Any], bool]:
    """Record the result in one short transaction. The second value says whether the output file was recorded."""
    stdout_path = outcome.get("stdout_path")
    with scope(settings) as session:
        lost = fence(session) if fence is not None else None
        if lost is not None:
            recorded = release_claim(session, job, lost)
        else:
            recorded = _finish_model_job(session, job=job, require_running=True, **outcome)
        kept = isinstance(stdout_path, Path) and session.execute(
            text(
                "SELECT 1 FROM worker_job_artifacts WHERE job_id = CAST(:id AS uuid) "
                "AND artifact_type = 'stdout' AND path = :path"
            ),
            {"id": str(job["id"]), "path": stdout_path.as_posix()},
        ).first() is not None
    return recorded, kept


def release_claim(session: Session, job: Mapping[str, Any], code: str) -> dict[str, Any]:
    """Hand a job this caller claimed back to ROUTED without a result (OP-004); a job in any other state is left."""
    job_id = str(job["id"])
    released = session.execute(
        text("UPDATE worker_jobs SET status = 'ROUTED', started_at = NULL "
             "WHERE id = CAST(:id AS uuid) AND status = 'RUNNING' RETURNING id"), {"id": job_id}).first()
    _LOG.warning("worker.model_job.fenced", outcome="rejected", error_code=code, released=released is not None)
    if released is not None:
        # Queued again for the lease holder; the event type set is fixed by migration 0019, so the reason says why.
        _event(session, job_id, str(job["project_id"]), "JOB_QUEUED",
               {"requeued": True, "result_discarded": True, "reason": code})
    return get_job(session, job_id)


def _deferred_claim_refusal(session: Session, job_id: str) -> dict[str, Any] | None:
    """Before a routed model job is claimed: it must still be within its deadline, its approval still valid, and its
    handoff byte-identical to the recorded digest. Otherwise the job is closed and the model is never called."""
    job = session.execute(
        text(
            """
            SELECT j.*, (now() > j.queued_at + make_interval(secs => j.timeout_seconds)) AS overdue,
                   a.status AS approval_status,
                   (a.expires_at IS NOT NULL AND a.expires_at <= now()) AS approval_expired
            FROM worker_jobs j LEFT JOIN control_approvals a ON a.id = j.approval_id
            WHERE j.id = CAST(:id AS uuid) AND j.status = 'ROUTED' AND j.worker_type = :worker_type
            FOR UPDATE OF j
            """
        ),
        {"id": job_id, "worker_type": WorkerType.OLLAMA.value},
    ).mappings().first()
    if job is None:
        return None
    handoff = session.execute(
        text(
            "SELECT path, sha256 FROM worker_job_artifacts WHERE job_id = CAST(:id AS uuid) "
            "AND artifact_type = 'handoff_json' ORDER BY created_at LIMIT 1"
        ),
        {"id": job_id},
    ).mappings().first()
    status, code = "", ""
    if job["overdue"]:
        status, code = "TIMED_OUT", "JOB_DEADLINE_EXCEEDED"
    elif job["approval_status"] == "CANCELLED":
        status, code = "BLOCKED", APPROVAL_REVOKED
    elif job["approval_status"] != "APPROVED":
        status, code = "BLOCKED", APPROVAL_NOT_APPROVED
    elif job["approval_expired"]:
        status, code = "BLOCKED", APPROVAL_EXPIRED
    elif handoff is None or _file_sha256(Path(str(handoff["path"]))) != str(handoff["sha256"]):
        status, code = "FAILED", "HANDOFF_EVIDENCE_TAMPERED"
    if not status:
        return None
    return _finish_model_job(session, job=dict(job), status=status, error_code=code, validation_status="FAILED",
                             usage_metadata={"measured_execution": None},
                             result_summary=f"Routed model job closed before the call: {code}.")


def _file_sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None
