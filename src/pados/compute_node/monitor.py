# SPDX-License-Identifier: AGPL-3.0-only
"""The background look at the registered devices, while the API runs.

Once a minute, and only if devices are registered: one authenticated question per device with the registry's short time
limit, all devices at the same time, so a slow one delays nobody else. The same round tells a device what is still due
(its work was cancelled, its answer can be deleted), and frees work whose sender is gone so that it is picked up again.
"""
from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI

from pados.compute_node.device_messages import Told, settle_answer, settle_cancellation
from pados.compute_node.device_registry import devices, load_registry, registry_path
from pados.compute_node.dispatch import MAX_DISPATCHES, Dispatch, DispatchState, DispatchStore
from pados.compute_node.parallel import each_apart
from pados.compute_node.registry import NodeProber, NodeRegistration, NodeRegistry
from pados.config import Settings
from pados.logging_config import get_logger

INTERVAL_SECONDS = 60.0
ANSWER_KEPT_SECONDS = 600.0  # a result that nobody recorded in this time is asked for again as new work
_LOG = get_logger("pados.compute_node.monitor")
Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]
Release = Callable[[Settings, Dispatch], bool]


def _due(item: Dispatch, now: datetime) -> bool:
    """Whether the answer of this work can be deleted on the device: whoever would record it had time enough."""
    return item.answer_on_device and not item.open and item.updated_at < (
        now - timedelta(seconds=ANSWER_KEPT_SECONDS)).isoformat()


def _messages(registry: NodeRegistry, node_id: str | None) -> int:
    """Tell one device (``None``: those no longer registered) what is due. Stops at the first message it does not take."""
    known = {node.node_id for node in devices(registry)}
    now, told = datetime.now(UTC), 0
    for item in DispatchStore(registry.state_dir).recent(MAX_DISPATCHES * 2):
        if item.node_id != node_id and (node_id is not None or item.node_id in known):
            continue
        cancelled = item.state is DispatchState.CANCEL_PENDING
        if not cancelled and not _due(item, now):
            continue
        if (settle_cancellation if cancelled else settle_answer)(registry, item) is Told.NOT_NOW:
            break
        told += cancelled
    return told


def deliver_cancellations(registry: NodeRegistry) -> int:
    """How many cancellations were settled. Each device is asked apart from the others."""
    counts: list[int] = [_messages(registry, None)]
    each_apart(devices(registry), lambda node: counts.append(_messages(registry, node.node_id)))
    return sum(counts)


def _free(settings: Settings, registry: NodeRegistry, release: Release) -> None:
    for item in DispatchStore(registry.state_dir).orphans():
        try:
            release(settings, item)
        except Exception as exc:  # noqa: BLE001 - one piece of work must not keep the others
            _LOG.warning("device.monitor.release_failed", work_id=item.work_id, error=type(exc).__name__)


def run_round(settings: Settings, release: Release) -> None:
    path = registry_path(settings)
    if not path.is_file():
        return
    registry = load_registry(path)
    _free(settings, registry, release)
    prober = NodeProber(registry)

    def look(node: NodeRegistration) -> None:
        prober.probe(node)
        _messages(registry, node.node_id)

    each_apart(devices(registry), look)
    _messages(registry, None)


class DeviceMonitor:
    def __init__(self, settings: Settings, release: Release, *, interval: float = INTERVAL_SECONDS) -> None:
        self._settings, self._release, self._interval = settings, release, interval
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="pados-device-monitor", daemon=True)

    def _loop(self) -> None:
        while not self._stopped.is_set():
            try:
                run_round(self._settings, self._release)
            except Exception as exc:  # noqa: BLE001 - one failed round must not end the monitor
                _LOG.warning("device.monitor.round_failed", error=type(exc).__name__)
            self._stopped.wait(self._interval)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        self._thread.join(5)


def device_lifespan(settings: Settings, release: Release, inner: Lifespan | None = None) -> Lifespan:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        monitor = DeviceMonitor(settings, release)
        monitor.start()
        try:
            if inner is None:
                yield
            else:
                async with inner(app):
                    yield
        finally:
            await asyncio.to_thread(monitor.stop)

    return lifespan


def view_state(item: Dispatch) -> dict[str, Any]:
    """One piece of work for the devices page; no text of the work is stored, so none can be shown."""
    return {"work_id": item.work_id, "kind": item.kind, "node_id": item.node_id, "node_name": item.node_name,
            "model_id": item.model_id, "project_id": item.project_id, "state": item.state.value,
            "created_at": item.created_at, "updated_at": item.updated_at, "waiting_since": item.waiting_since,
            "code": item.code, "receipt_hash": item.receipt_hash, "can_cancel": item.open and item.kind == "WORKER_JOB"}
