# SPDX-License-Identifier: AGPL-3.0-only
"""What this node measured about its own computer: cores, memory and GPU memory, from the existing device profiler.

The values are the node's own statement, like its model list: they help to choose and explain, and authorize nothing.
Measuring starts programs such as ``nvidia-smi``, so it runs in the background at most once a minute and an answer to
the controller never waits for it. Without a measurement the field is absent; nothing is filled in.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime

from pados.compute_node.manifest import MeasuredGpu, MeasuredResources
from pados.local_intelligence.device import DeviceProfile, DeviceProfiler
from pados.logging_config import get_logger

REFRESH_SECONDS = 60.0


def measured_resources(profile: DeviceProfile) -> MeasuredResources:
    """The part of the profile a controller needs; no host name, path, driver list or user name leaves the node."""
    measured_at: datetime = profile.measured_at
    return MeasuredResources(
        measured_at=measured_at.isoformat(), logical_cores=profile.cpu.logical_cores,
        ram_total_mb=profile.memory.total_mb if profile.memory else None,
        ram_available_mb=profile.memory.available_mb if profile.memory else None,
        gpu_status=profile.gpu.status.value,
        gpus=tuple(MeasuredGpu(name=item.name, vram_total_mb=item.vram_total_mb, vram_free_mb=item.vram_free_mb)
                   for item in profile.gpu.devices[:8]))


class HostResources:
    def __init__(self, measure: Callable[[], DeviceProfile] | None = None, *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._measure = measure or (lambda: DeviceProfiler.local().profile())
        self._clock = clock
        self._lock = threading.Lock()
        self._latest: MeasuredResources | None = None
        self._started_at: float | None = None
        self._worker: threading.Thread | None = None

    def refresh(self) -> None:
        try:
            latest = measured_resources(self._measure())
        except Exception as exc:  # noqa: BLE001 - a node without a measurement still serves; the field stays absent
            get_logger("pados.compute_node").warning("node.resources.not_measured", error=type(exc).__name__)
            return
        with self._lock:
            self._latest = latest

    def current(self) -> MeasuredResources | None:
        """The last measurement, at once. A due measurement is started in the background."""
        with self._lock:
            due = self._started_at is None or self._clock() - self._started_at >= REFRESH_SECONDS
            idle = self._worker is None or not self._worker.is_alive()
            if due and idle:
                self._started_at = self._clock()
                self._worker = threading.Thread(target=self.refresh, name="pados-node-resources", daemon=True)
                self._worker.start()
            return self._latest
