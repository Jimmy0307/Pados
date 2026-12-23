# SPDX-License-Identifier: AGPL-3.0-only
"""The background look at the registered devices, while the API runs.

Once a minute, and only if devices are registered: one authenticated question per device with the registry's short time
limit, one device after the other, so a round costs at most that limit per device. The same round tells a returned
device that its work was cancelled, and frees work whose sender is gone so that it can be picked up again.
"""
from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI

from pados.compute_node.device_registry import DeviceError, device, devices, load_registry, registry_path
from pados.compute_node.dispatch import Dispatch, DispatchState, DispatchStore
from pados.compute_node.registry import NodeClientError, NodeProber, NodeRegistry
from pados.config import Settings
from pados.logging_config import get_logger

INTERVAL_SECONDS = 60.0
_LOG = get_logger("pados.compute_node.monitor")
Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]
Release = Callable[[Settings, Dispatch], bool]


def _tell(registry: NodeRegistry, item: Dispatch) -> bool:
    """Cancel one job on its device. False: the device still does not answer."""
    try:
        node = device(registry, item.node_id)
    except DeviceError:
        return True  # the device was removed; it ends the job by its own time limit
    prober = NodeProber(registry)
    try:
        with prober.boundary.resolved({node.auth_ref}, authorized_refs={node.auth_ref}) as values:
            client = prober.client(node, values[node.auth_ref].reveal())
            try:
                client.cancel(str(item.device_job_id))
            finally:
                client.close()
    except NodeClientError as exc:
        return exc.status == 404  # the device does not know the job, so there is nothing to stop
    except PermissionError:
        return True  # the credential is gone, so nothing can be told
    return True


def deliver_cancellations(registry: NodeRegistry) -> int:
    store, told = DispatchStore(registry.state_dir), 0
    for item in store.recent():
        if item.state is DispatchState.CANCEL_PENDING and _tell(registry, item):
            store.save(replace(item, state=DispatchState.CANCELLED, updated_at=datetime.now(UTC).isoformat()))
            told += 1
    return told


def run_round(settings: Settings, release: Release) -> None:
    path = registry_path(settings)
    if not path.is_file():
        return
    registry = load_registry(path)
    registered = devices(registry)
    prober = NodeProber(registry)
    for node in registered:
        prober.probe(node)
    if registered:
        deliver_cancellations(registry)
    for item in DispatchStore(registry.state_dir).orphans():
        release(settings, item)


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
