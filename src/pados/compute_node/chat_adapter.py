# SPDX-License-Identifier: AGPL-3.0-only
"""One approved piece of model work on one device, in the shape the worker expects of a chat provider.

The request id comes from the work itself and is on disk before anything is sent. If this process or the connection
ends in between, the next attempt for the same work finds the file, asks the same device for the same request and gets
the one result. Whether the device may have the work is asked again before each of these calls (``permission``).
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pados.compute_node.approval_notice import TargetMode
from pados.compute_node.attachment import CANCELLED
from pados.compute_node.device_messages import settle_answer
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import (
    Dispatch,
    DispatchStore,
    TrackedDispatch,
    new_dispatch,
    stable_request_id,
)
from pados.compute_node.failures import NodeExecutionError, NotAllowed, RecordsAway, plain_text
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.permission import SendPermission, Standing
from pados.compute_node.provider import (
    LocalInferenceProvider,
    NodeExecution,
    NodeRoute,
    RouteIntent,
    RoutingDenied,
)
from pados.compute_node.receipts import ReceiptLedger
from pados.config import Settings
from pados.operability.database_away import database_is_away
from pados.enterprise.classification import DataClassification
from pados.operability.stop_signal import RUN_CANCELLED, StepStopped, stop_reason
from pados.worker.prompt import ModelWindow

OUTPUT_PATH = "answer.txt"
POLL_SECONDS = 1.0  # each look also reads the permission again
RETRY_SECONDS = 2.0
WINDOW = ModelWindow()  # what the text is cut to, and the output asked for
_MAX_COUNT = 2**53
_MAY_COME_BACK = ("NODE_OFFLINE", "NODE_BUSY")


class DeviceCallFailed(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class DeviceWork:
    work_id: str
    node_id: str
    project_id: str
    classification: DataClassification
    timeout_seconds: float
    kind: str = "WORKER_JOB"
    work_request_id: str | None = None  # its own rule beats the project's
    routed: TargetMode | None = None  # the rule under which the device was chosen

    @property
    def request_id(self) -> str:
        return stable_request_id(self.kind, self.work_id)


def _usage(runtime: Mapping[str, Any]) -> dict[str, Any]:
    """Token counts as the device's runtime reported them, under the names the usage record reads."""
    usage = runtime.get("usage") if isinstance(runtime.get("usage"), Mapping) else {}
    assert isinstance(usage, Mapping)
    counts = {"prompt_eval_count": runtime.get("prompt_eval_count", usage.get("prompt_tokens")),
              "eval_count": runtime.get("eval_count", usage.get("completion_tokens")),
              "total_duration": runtime.get("total_duration")}
    return {key: value for key, value in counts.items()
            if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _MAX_COUNT}


class DeviceChatProvider:
    """``chat`` and ``last_evidence`` of the worker's provider contract. The answer is returned only after the
    device's record, its artifact hash and the current permission were checked. ``standing`` reads what the caller's
    records say now about the approval and the level of the work."""

    def __init__(self, settings: Settings, work: DeviceWork, *, standing: Callable[[], Standing],
                 cancelled: Callable[[], bool] = lambda: False, wait: bool = True) -> None:
        self._settings = settings
        self.work = work
        self._permission = SendPermission(settings, work.project_id, work.classification, standing,
                                          work.work_request_id, work.routed)
        registry = load_registry(registry_path(settings))
        self.reattach_seconds = registry.reattach_seconds if wait else 0.0
        self._store = DispatchStore(registry.state_dir)
        self._ledger = ReceiptLedger(registry.state_dir)
        self._cancelled = cancelled
        self.window = WINDOW
        self.last_evidence: dict[str, Any] | None = None

    def _must_end(self) -> bool:
        """Cancelled here means: end it on the device too. When only this server stops, the device keeps the work and
        the record on disk stays open, so the next server asks for the same request."""
        reason = stop_reason()
        if reason is not None and reason != RUN_CANCELLED:
            raise StepStopped(reason)
        return reason is not None or self._cancelled()

    async def chat(self, prompt: str, *, response_schema: dict[str, Any] | None = None) -> str:
        del response_schema  # a device's output is checked by the caller; no constrained mode is claimed
        return await asyncio.to_thread(self.run, prompt)

    def run(self, prompt: str) -> str:
        earlier = self._store.load(self.work.request_id)
        if earlier is not None:
            watch = self._tracked(earlier, sent_before=True)
            watch.taken_up()
            earlier = watch.item
        try:
            provider, route = self._route(earlier)
        except NotAllowed as exc:
            if earlier is not None:
                self._tracked(earlier, sent_before=True).not_allowed(exc.code)
            raise DeviceCallFailed(exc.code[:120]) from None
        except RoutingDenied as exc:
            reasons = [str(item.get("reason", "")).split(":", 1)[0] for item in exc.considered]
            raise DeviceCallFailed(f"DEVICE_UNAVAILABLE:{(reasons or ['NOT_REGISTERED'])[0]}"[:120]) from None
        tracked = self._tracked(earlier or self._dispatch(route), sent_before=earlier is not None)
        try:
            execution = provider.execute(
                route, run_id=self.work.work_id, work_package_id=self.work.work_id,
                inputs=[{"messages": [{"role": "user", "content": prompt}]}], output_path=OUTPUT_PATH,
                allowed_paths=(OUTPUT_PATH,), timeout_seconds=tracked.item.timeout_seconds,
                max_output_tokens=min(WINDOW.output_tokens, route.descriptor.limits.max_output_tokens),
                request_id=self.work.request_id, watch=tracked)
            answer = plain_text(execution.artifact_bytes)
        except NodeExecutionError as exc:
            if isinstance(exc, NotAllowed):
                tracked.not_allowed(exc.code)
            elif exc.code == CANCELLED:
                tracked.cancelled()
            else:
                tracked.failed(exc.code)
            raise DeviceCallFailed(exc.code[:120]) from None
        except PermissionError as exc:  # the credential is gone
            tracked.failed(str(exc))
            raise DeviceCallFailed(str(exc)[:120]) from None
        self._ledger.append(execution.receipt)
        tracked.succeeded(execution.receipt["receipt_hash"])
        self.last_evidence = self._evidence(execution)
        return answer

    def recorded(self) -> None:
        """The caller stored the result: the device may delete its copy. If it cannot be told now, the background
        look tells it, and the device deletes it by itself after a while."""
        item = self._store.load(self.work.request_id)
        if item is not None and item.answer_on_device:
            settle_answer(load_registry(registry_path(self._settings)), item)

    def _tracked(self, item: Dispatch, *, sent_before: bool) -> TrackedDispatch:
        return TrackedDispatch(self._store, item, cancelled=self._must_end, sent_before=sent_before)

    def _dispatch(self, route: NodeRoute) -> Dispatch:
        return new_dispatch(
            work_id=self.work.work_id, request_id=self.work.request_id, node_id=self.work.node_id,
            node_name=route.registration.node_name or route.descriptor.node_name, model_id=route.model.model_id,
            project_id=self.work.project_id, kind=self.work.kind,
            timeout_seconds=min(self.work.timeout_seconds, route.descriptor.limits.max_timeout_seconds))

    def _provider(self, model_id: str | None, deadline: float) -> LocalInferenceProvider:
        """With the list of devices as it is now; each later call asks for the permission again. What the search for the device
        already waited is not waited a second time."""
        registry = self._permission.still_allowed(self.work.node_id, model_id=model_id)
        return LocalInferenceProvider(
            registry, poll_interval=POLL_SECONDS, reattach_seconds=max(0.0, deadline - time.monotonic()),
            allowed=lambda node, model: self._permission.still_allowed(node.node_id, used=node, model_id=model))

    def _route(self, earlier: Dispatch | None) -> tuple[LocalInferenceProvider, NodeRoute]:
        """Check the device now. Work it may already have is waited for; new work is not sent to a silent device. While our
        own records are away nothing is asked of the device, and work it may have is not ended there yet."""
        intent = RouteIntent(NodeCapability.LOCAL_INFERENCE, self.work.classification, self.work.project_id,
                             model_id=earlier.model_id if earlier else None)
        deadline = time.monotonic() + self.reattach_seconds
        watch = None if earlier is None else self._tracked(earlier, sent_before=True)
        while True:
            try:
                provider = self._provider(intent.model_id, deadline)
                return provider, provider.route(intent)
            except RecordsAway:
                if time.monotonic() >= deadline:
                    raise
            except RoutingDenied as exc:
                gone = any(str(item.get("reason", "")).startswith(_MAY_COME_BACK) for item in exc.considered)
                if watch is None or not gone or time.monotonic() >= deadline:
                    raise
                watch.waiting_for_device("NODE_OFFLINE")
            if self._cancel_known(watch):
                if watch is not None:
                    watch.cancelled()
                raise DeviceCallFailed(CANCELLED)
            time.sleep(max(0.0, min(RETRY_SECONDS, deadline - time.monotonic())))

    def _cancel_known(self, watch: TrackedDispatch | None) -> bool:
        try:
            return self._must_end() if watch is None else watch.cancel_requested()
        except Exception as exc:
            if database_is_away(exc):
                return False  # not known; the permission is read again before anything is sent
            raise

    def _evidence(self, execution: NodeExecution) -> dict[str, Any]:
        """What the job records. ``measured`` is false: PADOS has not measured this model on that device."""
        route, record = execution.route, execution.record
        return {"model_ref": route.model.model_id, "provider_id": f"device:{self.work.node_id}",
                "runtime_ref": route.model.backend_model, "measured": False,
                "runtime": _usage(record.get("runtime") or {}),
                "device": {"node_id": self.work.node_id, "name": route.registration.node_name,
                           "device_job_id": record["job_id"], "receipt_hash": execution.receipt["receipt_hash"],
                           "output_sha256": record["artifacts"][0]["sha256"],
                           "classification": self.work.classification.value}}


