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

from pados.compute_node.approval_notice import NOT_COVERED, approved_devices
from pados.compute_node.chat_adapter import DeviceChatProvider, DeviceWork
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import Dispatch, DispatchState, DispatchStore
from pados.compute_node.targets import DEVICE_WORKER, Arranged, approval_notice, arrange
from pados.config import Settings
from pados.corpus.associations import project_classification
from pados.enterprise.classification import DataClassification
from pados.work_kinds.inputs import document_ids
from pados.worker.router import RoutingDecision
from pados.worker.schemas import WorkerSpec
from pados.worker.step_inputs import knowledge_reader

_CANCEL_CHECK_SECONDS = 1.0
_CONNECTION_MARGIN_SECONDS = 30  # the checks before and after the run


def candidates(session: Session, workers: Mapping[str, WorkerSpec], settings: Any, *, project_id: str,
               request_id: str, approval_id: str) -> Arranged:
    """The project's own recorded level decides whether a device may see the work; an unknown one is the strictest.
    A document of the work is never above that level (``work_kinds.inputs``). Only devices the approval names count."""
    if not isinstance(settings, Settings):
        return Arranged(dict(workers), "")
    summary = session.execute(text("SELECT proposal_summary FROM control_approvals WHERE id = CAST(:id AS uuid)"),
                              {"id": approval_id}).scalar_one_or_none()
    return arrange(workers, settings, project_id=project_id, request_id=request_id,
                   classification=project_classification(session, UUID(project_id)),
                   approved=approved_devices(str(summary or "")))


def refusal(decision: RoutingDecision) -> str | None:
    """The code when a device could have done the work and only the approval does not cover it."""
    uncovered = any(item["capability_fit"] and item["reason"] == NOT_COVERED for item in decision.considered)
    return NOT_COVERED if decision.selected_worker_id is None and uncovered else None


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
        last[0] = time.monotonic()
        with session_scope(settings) as session:
            status = session.execute(text("SELECT status FROM worker_jobs WHERE id = CAST(:id AS uuid)"),
                                     {"id": job_id}).scalar_one_or_none()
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
    with knowledge_reader(settings) as reader:
        found = reader.levels(project_id, document_ids=wanted, hashes=())
    if set(found) != set(wanted):
        raise DeviceInputRefused("WORK_DOCUMENT_NOT_FOUND")
    return max([level, *found.values()], key=lambda item: item.rank)


class DeviceInputRefused(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def device_call(settings: Settings, job: Mapping[str, Any], folder: Path) -> tuple[DeviceChatProvider, int]:
    """The provider for this job and the time the caller has to allow it. ``folder`` holds the job's frozen input.

    Only a job claimed in its own short transaction (RUNNING) may wait for a lost device: the other path holds the
    caller's transaction open during the call."""
    claimed = str(job["status"]) == "RUNNING"
    project_id = str(job["project_id"])
    level = _level(settings, project_id, folder)
    extra = extra_seconds(settings, str(job["worker_id"]))
    run_seconds = max(1, min(int(job["timeout_seconds"]) - extra, int(settings.local_inference_timeout_seconds)))
    provider = DeviceChatProvider(
        settings, DeviceWork(str(job["id"]), str(job["worker_id"]).removeprefix(DEVICE_WORKER), project_id, level,
                             run_seconds),
        cancelled=_still_wanted(settings, str(job["id"])), wait=claimed)
    return provider, run_seconds + (extra if claimed else _CONNECTION_MARGIN_SECONDS)


def release_orphan(settings: Settings, item: Dispatch) -> bool:
    """Work whose sender is gone goes back from RUNNING to ROUTED, so the next step of its loop picks it up.

    That step sends the same request id, so the device answers with the job it already has: nothing runs twice."""
    from pados.db import session_scope
    from pados.worker.service import get_job, release_claim

    store = DispatchStore(load_registry(registry_path(settings)).state_dir)
    if item.kind != "WORKER_JOB":
        store.save(replace(item, state=DispatchState.FAILED, code="SENDER_GONE"))
        return False
    with session_scope(settings) as session:
        found = session.execute(text("SELECT status FROM worker_jobs WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                                {"id": item.work_id}).scalar_one_or_none()
        current = store.load(item.request_id)
        if current is None or current.updated_at != item.updated_at:
            return False  # somebody follows it again
        if found == "RUNNING":
            release_claim(session, get_job(session, item.work_id), "DEVICE_WORK_SENDER_GONE")
            return True
    if found not in {"ROUTED", "QUEUED"}:  # the job ended without this result
        store.save(replace(item, state=DispatchState.CANCEL_PENDING if item.device_job_id else DispatchState.CANCELLED))
    return False
