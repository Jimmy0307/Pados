# SPDX-License-Identifier: AGPL-3.0-only
"""What this computer sent to which device, and how far it got.

One small file per piece of work, written before anything is sent. The request id in it is derived from the work itself,
so a second attempt to send the same work, also after a restart here, reaches the same job on the device. The files
hold ids, states and codes, never the text of the work. They are evidence for the owner's page and decide nothing: the
result is recorded once by the caller's own state change, not here.
"""
from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from pados.compute_node.failures import bounded_code
from pados.connectivity.storage import atomic_write_json, read_json

MAX_DISPATCHES = 300
HEARTBEAT_SECONDS = 20.0
ORPHAN_AFTER_SECONDS = 90.0  # nobody is following this work any more: the process that sent it is gone


class DispatchState(StrEnum):
    SENDING = "SENDING"
    RUNNING = "RUNNING"
    WAITING_DEVICE = "WAITING_DEVICE"  # the connection is lost; the work is asked for again
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    INTERRUPTED = "INTERRUPTED"  # the device restarted while it worked
    CANCEL_PENDING = "CANCEL_PENDING"  # ended here; the device has not confirmed that it ended it too
    CANCELLED = "CANCELLED"


OPEN = frozenset({DispatchState.SENDING, DispatchState.RUNNING, DispatchState.WAITING_DEVICE})


@dataclass(frozen=True)
class Dispatch:
    work_id: str
    request_id: str
    node_id: str
    node_name: str
    model_id: str
    project_id: str
    state: DispatchState
    created_at: str
    updated_at: str
    kind: str = "WORKER_JOB"
    device_job_id: str | None = None
    code: str | None = None
    waiting_since: str | None = None
    timeout_seconds: float = 60  # part of what was sent: a repeated request must be the same request
    receipt_hash: str | None = None
    answer_on_device: bool = False  # the device still holds the answer and may delete it

    @property
    def open(self) -> bool:
        return self.state in OPEN


def _now() -> str:
    return datetime.now(UTC).isoformat()


def stable_request_id(kind: str, *parts: str) -> str:
    """The same work always gets the same id, whoever sends it and however often."""
    joined = "\x1f".join((kind, *parts))
    return f"{kind.lower()}:{hashlib.sha256(joined.encode('utf-8')).hexdigest()}"


class DispatchStore:
    def __init__(self, state_dir: Path) -> None:
        self.root = state_dir / "dispatch"

    def _path(self, request_id: str) -> Path:
        return self.root / f"{hashlib.sha256(request_id.encode('utf-8')).hexdigest()}.json"

    def save(self, item: Dispatch) -> None:
        path = self._path(item.request_id)
        fresh = not path.exists()
        atomic_write_json(path, asdict(item))
        if fresh:
            self._prune()

    def load(self, request_id: str) -> Dispatch | None:
        return _dispatch(read_json(self._path(request_id)))

    def recent(self, limit: int = 50) -> list[Dispatch]:
        """Newest change first."""
        files = self.root.glob("*.json") if self.root.is_dir() else ()
        found = [item for path in files if (item := _dispatch(read_json(path))) is not None]
        return sorted(found, key=lambda item: item.updated_at, reverse=True)[:limit]

    def orphans(self, *, now: datetime | None = None) -> list[Dispatch]:
        limit = ((now or datetime.now(UTC)) - timedelta(seconds=ORPHAN_AFTER_SECONDS)).isoformat()
        return [item for item in self.recent(MAX_DISPATCHES) if item.open and item.updated_at < limit]

    def _prune(self) -> None:
        ended = [item for item in self.recent(MAX_DISPATCHES * 2)
                 if not item.open and item.state is not DispatchState.CANCEL_PENDING]
        for old in ended[MAX_DISPATCHES:]:
            self._path(old.request_id).unlink(missing_ok=True)


def _dispatch(document: Any) -> Dispatch | None:
    if not isinstance(document, dict):
        return None
    try:
        return Dispatch(**{**document, "state": DispatchState(document["state"])})
    except (KeyError, TypeError, ValueError):
        return None


class TrackedDispatch:
    """The ``JobWatch`` that keeps the file up to date and asks the caller whether the work was cancelled."""

    def __init__(self, store: DispatchStore, item: Dispatch, *, cancelled: Callable[[], bool] = lambda: False,
                 sent_before: bool = False) -> None:
        self._store = store
        self._item = item
        self._device_may_have_it = sent_before
        self._device_confirmed = False
        self._cancelled = cancelled
        self._beat = time.monotonic()

    @property
    def item(self) -> Dispatch:
        return self._item

    def _to(self, state: DispatchState, **changes: Any) -> None:
        self._item = replace(self._item, state=state, updated_at=_now(), **changes)
        self._store.save(self._item)
        self._beat = time.monotonic()

    def taken_up(self) -> None:
        """This process follows work of an earlier one from now on. Said at once: the file may be older than the time
        after which the background look calls its sender gone."""
        if self._item.open:
            self._to(self._item.state)

    def sending(self, request: dict[str, Any]) -> None:
        del request
        self._device_may_have_it = True
        self._to(DispatchState.SENDING)

    def running(self, record: dict[str, Any]) -> None:
        self._to(DispatchState.RUNNING, device_job_id=bounded_code(record.get("job_id")), waiting_since=None, code=None)

    def waiting_for_device(self, code: str) -> None:
        if self._item.state is not DispatchState.WAITING_DEVICE:
            self._to(DispatchState.WAITING_DEVICE, waiting_since=_now(), code=bounded_code(code))

    def cancel_requested(self) -> bool:
        """Asked at every poll, so this is also where the file learns that somebody still follows the work."""
        if time.monotonic() - self._beat >= HEARTBEAT_SECONDS:
            self._to(self._item.state)
        return self._cancelled()

    def succeeded(self, receipt_hash: str) -> None:
        self._to(DispatchState.SUCCEEDED, waiting_since=None, code=None, receipt_hash=receipt_hash,
                 answer_on_device=True)

    def failed(self, code: str) -> None:
        self._to(DispatchState.INTERRUPTED if code.startswith("JOB_INTERRUPTED") else DispatchState.FAILED,
                 waiting_since=None, code=bounded_code(code),
                 answer_on_device=self._item.device_job_id is not None)  # refused or never fetched: delete it there

    def ended_there(self) -> None:
        """The device confirmed that the job is over and its answer deleted, or that it never had one."""
        self._device_confirmed = True

    def cancelled(self, code: str | None = None) -> None:
        """CANCELLED only once the device confirmed it. Until then it still has to hear it, also when the connection
        was lost before its job id was known (``monitor.deliver_cancellations``)."""
        unheard = self._device_may_have_it and not self._device_confirmed
        self._to(DispatchState.CANCEL_PENDING if unheard else DispatchState.CANCELLED, waiting_since=None,
                 code=bounded_code(code))

    def not_allowed(self, code: str) -> None:
        """The permission was taken back: work the device may have is ended there, other work was never sent."""
        if self._device_may_have_it:
            self.cancelled(code)
        else:
            self.failed(code)


def new_dispatch(*, work_id: str, request_id: str, node_id: str, node_name: str, model_id: str, project_id: str,
                 kind: str = "WORKER_JOB", timeout_seconds: float = 60) -> Dispatch:
    now = _now()
    return Dispatch(work_id, request_id, node_id, node_name, model_id, project_id, DispatchState.SENDING, now, now, kind,
                    timeout_seconds=timeout_seconds)
