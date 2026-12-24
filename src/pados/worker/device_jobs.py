# SPDX-License-Identifier: AGPL-3.0-only
"""The worker's side of running a model job on a device: candidates for a route, and the call of a claimed job.

Kept apart from ``worker.service`` so that the state changes of a job stay in one place: nothing here writes one.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.compute_node.approval_notice import NO_PICTURES, NOT_COVERED, TargetMode, approved_devices
from pados.compute_node.chat_adapter import DeviceChatProvider, DeviceWork
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import (
    ORPHAN_AFTER_SECONDS,
    Dispatch,
    DispatchState,
    DispatchStore,
)
from pados.compute_node.failures import RecordsAway
from pados.compute_node.permission import Standing
from pados.compute_node.targets import (
    DEVICE_WORKER,
    Arranged,
    approval_notice,
    arrange,
    routed_mode,
)
from pados.config import Settings
from pados.control.approval_subject import APPROVAL_EXPIRED, APPROVAL_NOT_APPROVED, APPROVAL_REVOKED
from pados.corpus.associations import project_classification
from pados.enterprise.classification import DataClassification
from pados.logging_config import get_logger
from pados.project_knowledge.errors import KnowledgeError
from pados.work_kinds.inputs import document_ids, job_holds_pictures, request_shows_pictures
from pados.worker.router import RoutingDecision
from pados.worker.schemas import WorkerSpec
from pados.worker.step_inputs import kept_work, knowledge_reader

_CANCEL_CHECK_SECONDS = 0.5
_LOG = get_logger("pados.worker.device_jobs")
_CONNECTION_MARGIN_SECONDS = 30  # the checks before and after the run


def candidates(session: Session, workers: Mapping[str, WorkerSpec], settings: Any, *, project_id: str,
               request_id: str, approval_id: str, body: str, sequence: int | None) -> Arranged:
    """The project's own recorded level decides whether a device may see the work; an unknown one is the strictest.
    A document of the work is never above that level (``work_kinds.inputs``). Only devices the approval names count.
    ``body`` and ``sequence``: the stored request and its step, which say whether pictures belong to it."""
    if not isinstance(settings, Settings):
        return Arranged(dict(workers), "")
    summary = session.execute(text("SELECT proposal_summary FROM control_approvals WHERE id = CAST(:id AS uuid)"),
                              {"id": approval_id}).scalar_one_or_none()
    return arrange(workers, settings, project_id=project_id, request_id=request_id,
                   classification=project_classification(session, UUID(project_id)),
                   approved=approved_devices(str(summary or "")),
                   pictures=request_shows_pictures(body, sequence, kept_work(session, request_id)))


def refusal(decision: RoutingDecision) -> str | None:
    """The code when no worker is left and a device is out only because of the approval or of pictures."""
    if decision.selected_worker_id is not None:
        return None
    reasons = {item["reason"] for item in decision.considered if item["capability_fit"]}
    return next((code for code in (NO_PICTURES, NOT_COVERED) if code in reasons), None)


def notice(session: Session, settings: Any, *, project_id: str, request_id: str) -> str:
    """What the approval of model work says about other computers (``compute_node.approval_notice``)."""
    if not isinstance(settings, Settings):
        return ""
    return approval_notice(settings, project_id=project_id, request_id=request_id,
                           classification=project_classification(session, UUID(project_id)))


def extra_seconds(settings: Any, worker_id: str) -> int:
    """What a device job may take beyond its own time limit: the bounded wait for a device that is gone."""
    if not worker_id.startswith(DEVICE_WORKER):
        return 0
    return int(load_registry(registry_path(settings)).reattach_seconds) + _CONNECTION_MARGIN_SECONDS


def is_device_job(job: Mapping[str, Any]) -> bool:
    return str(job.get("worker_id", "")).startswith(DEVICE_WORKER)


def _still_wanted(settings: Any, job_id: str) -> Callable[[], bool]:
    """True once the job left RUNNING (cancelled, or timed out). Asked often, so the database is read once a second."""
    from pados.db import session_scope

    last = [0.0]

    def cancelled() -> bool:
        if time.monotonic() - last[0] < _CANCEL_CHECK_SECONDS:
            return False
        with session_scope(settings) as session:
            status = session.execute(text("SELECT status FROM worker_jobs WHERE id = CAST(:id AS uuid)"),
                                     {"id": job_id}).scalar_one_or_none()
        last[0] = time.monotonic()  # only an answer counts as read
        return status in {"CANCELLED", "TIMED_OUT"}

    return cancelled


def _level(settings: Settings, project_id: str, folder: Path) -> DataClassification:
    """The strictest level now of the project and of every document in the job's input, read again before sending."""
    from pados.db import session_scope

    with session_scope(settings) as session:
        level = project_classification(session, UUID(project_id))
    wanted = document_ids(folder)
    if not wanted:
        return level
    try:
        with knowledge_reader(settings) as reader:
            found = reader.levels(project_id, document_ids=wanted, hashes=())
    except KnowledgeError as exc:
        if exc.code != "KNOWLEDGE_UNAVAILABLE":
            raise
        raise RecordsAway from None  # the documents have a database of their own
    if set(found) != set(wanted):
        raise DeviceInputRefused("WORK_DOCUMENT_NOT_FOUND")
    return max([level, *found.values()], key=lambda item: item.rank)


class DeviceInputRefused(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


_NOW = text("""
    SELECT a.status, (a.expires_at IS NOT NULL AND a.expires_at <= now()) AS expired, a.proposal_summary,
           p.status AS project_status
    FROM worker_jobs j JOIN projects p ON p.id = j.project_id LEFT JOIN control_approvals a ON a.id = j.approval_id
    WHERE j.id = CAST(:id AS uuid)""")


def _standing(settings: Settings, job: Mapping[str, Any], folder: Path) -> Standing:
    """The job's approval, its project and the level of everything in its input, as the database has them now."""
    from pados.db import session_scope

    with session_scope(settings) as session:
        row = session.execute(_NOW, {"id": str(job["id"])}).mappings().one()
    refusal = None
    if row["status"] == "CANCELLED":
        refusal = APPROVAL_REVOKED
    elif row["status"] != "APPROVED":
        refusal = APPROVAL_NOT_APPROVED
    elif row["expired"]:
        refusal = APPROVAL_EXPIRED
    elif str(row["project_status"]).upper() != "ACTIVE":
        refusal = "PROJECT_NOT_ACTIVE"
    return Standing(_level(settings, str(job["project_id"]), folder), approved_devices(str(row["proposal_summary"] or "")),
                    refusal)


def device_call(settings: Settings, job: Mapping[str, Any], folder: Path) -> tuple[DeviceChatProvider, int]:
    """The provider for this job and the time the caller has to allow it. ``folder`` holds the job's frozen input.

    Only for a job claimed in its own short transaction (RUNNING): the call may wait long for a lost device."""
    if str(job["status"]) != "RUNNING":
        raise DeviceInputRefused("DEVICE_JOB_NOT_CLAIMED")
    if job_holds_pictures(folder):  # the router already keeps such a step here
        raise DeviceInputRefused(NO_PICTURES)
    project_id = str(job["project_id"])
    level = _level(settings, project_id, folder)
    extra = extra_seconds(settings, str(job["worker_id"]))
    run_seconds = max(1, min(int(job["timeout_seconds"]) - extra, int(settings.local_inference_timeout_seconds)))
    work = DeviceWork(str(job["id"]), str(job["worker_id"]).removeprefix(DEVICE_WORKER), project_id, level, run_seconds,
                      work_request_id=str(job["request_id"]),
                      routed=routed_mode(str(job["routing_explanation"] or "")) or TargetMode.DEVICE_FIRST)
    provider = DeviceChatProvider(settings, work, standing=lambda: _standing(settings, job, folder),
                                  cancelled=_still_wanted(settings, str(job["id"])))
    return provider, run_seconds + extra


def answer_recorded(provider: Any) -> None:
    """After the result is in the database. A failure here changes nothing: the device is told again later."""
    if not isinstance(provider, DeviceChatProvider):
        return
    try:
        provider.recorded()
    except Exception as exc:  # noqa: BLE001 - the job is over; only the device's copy is still there
        _LOG.warning("device.answer_not_deleted", error=type(exc).__name__)


_CLAIM = text("""
    SELECT status, COALESCE(started_at > now() - make_interval(secs => :seconds), false) AS just_claimed
    FROM worker_jobs WHERE id = CAST(:id AS uuid) FOR UPDATE""")


def release_orphan(settings: Settings, item: Dispatch) -> bool:
    """Work whose sender is gone goes back from RUNNING to ROUTED, so the next step of its loop picks it up.

    That step sends the same request id, so the device answers with the job it already has: nothing runs twice."""
    from pados.db import session_scope
    from pados.worker.service import get_job, release_claim

    store = DispatchStore(load_registry(registry_path(settings)).state_dir)
    if item.kind != "WORKER_JOB":
        store.save(replace(item, state=DispatchState.CANCEL_PENDING, code="SENDER_GONE"))
        return False
    with session_scope(settings) as session:
        row = session.execute(_CLAIM, {"id": item.work_id, "seconds": ORPHAN_AFTER_SECONDS}).one_or_none()
        found = None if row is None else row.status
        current = store.load(item.request_id)
        if current is None or current.updated_at != item.updated_at:
            return False  # somebody follows it again
        if row is not None and found == "RUNNING" and row.just_claimed:
            return False  # somebody took it a moment ago and did not write the file yet
        if found == "RUNNING":
            release_claim(session, get_job(session, item.work_id), "DEVICE_WORK_SENDER_GONE")
            return True
    if found not in {"ROUTED", "QUEUED"}:  # the job ended without this result
        store.save(replace(item, state=DispatchState.CANCEL_PENDING))  # the device may have it, known job id or not
    return False
