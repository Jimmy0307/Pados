# SPDX-License-Identifier: AGPL-3.0-only
"""Following one node job until it ends, also across a lost connection.

The request id is fixed before the first send, and the node answers a repeated id with the job it already has. So after
a lost connection the same request is simply asked again: sending it twice cannot run it twice. The time spent waiting
for a node that stopped answering is bounded for the whole job (``reattach_seconds``).
"""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol

from pados.compute_node.failures import NodeExecutionError, failure_evidence
from pados.compute_node.registry import NodeClient, NodeClientError

OPEN_STATES = frozenset({"QUEUED", "RUNNING"})
CONNECTION_LOST = frozenset({"NODE_OFFLINE", "NODE_TIMEOUT"})
MAX_RETRY_PAUSE_SECONDS = 2.0
CANCELLED = "JOB_CANCELLED_BY_OWNER"


class JobWatch(Protocol):
    """Who is told how the job goes, and who may stop it."""

    def sending(self, request: dict[str, Any]) -> None: ...

    def running(self, record: dict[str, Any]) -> None: ...

    def waiting_for_device(self, code: str) -> None: ...

    def cancel_requested(self) -> bool: ...


class _Unwatched:
    def sending(self, request: dict[str, Any]) -> None:
        del request

    def running(self, record: dict[str, Any]) -> None:
        del record

    def waiting_for_device(self, code: str) -> None:
        del code

    def cancel_requested(self) -> bool:
        return False


class JobAttachment:
    def __init__(self, client: NodeClient, request: dict[str, Any], *, timeout_seconds: float, poll_interval: float,
                 reattach_seconds: float, watch: JobWatch | None = None) -> None:
        self._client = client
        self._request = request
        self._poll = poll_interval
        self._reattach = reattach_seconds
        self._watch = watch or _Unwatched()
        self._waited = 0.0
        self._deadline = time.monotonic() + timeout_seconds + 5

    def follow(self) -> dict[str, Any]:
        """The job's record in its final state."""
        self._watch.sending(self._request)
        record = self._answered(lambda: self._client.execute(self._request), None)
        self._watch.running(record)
        while record.get("state") in OPEN_STATES:
            job_id = str(record["job_id"])
            if self._watch.cancel_requested():
                self._stop(job_id)
                raise NodeExecutionError(CANCELLED, failure=failure_evidence(self._request, record, "CANCELLED", CANCELLED))
            if time.monotonic() > self._deadline:
                self._stop(job_id)
                raise NodeExecutionError("JOB_TIMED_OUT", retryable=True, failure=failure_evidence(
                    self._request, record, "CLIENT_DEADLINE", "JOB_TIMED_OUT"))
            time.sleep(self._poll)
            record = self._answered(lambda: self._client.job(job_id), record)
        return record

    def artifact(self, artifact_id: str) -> tuple[bytes, str | None]:
        try:
            return self._answered(lambda: self._client.artifact(artifact_id), None)
        except NodeExecutionError as exc:
            if exc.status in {404, 409}:
                raise NodeExecutionError("ARTIFACT_MISSING" if exc.status == 404 else "ARTIFACT_TAMPERED") from None
            raise

    def _stop(self, job_id: str) -> None:
        try:
            self._client.cancel(job_id)
        except NodeClientError:
            pass  # the node ends the job by its own time limit

    def _answered[T](self, call: Callable[[], T], record: dict[str, Any] | None) -> T:
        lost_at: float | None = None
        pause = max(self._poll, 0.05)
        while True:
            try:
                answer = call()
            except NodeClientError as exc:
                now = time.monotonic()
                lost_at = now if lost_at is None else lost_at
                if exc.code not in CONNECTION_LOST or self._waited + now - lost_at >= self._reattach:
                    raise self._refused(exc, record) from None
                self._watch.waiting_for_device(exc.code)
                if self._watch.cancel_requested():
                    raise NodeExecutionError(CANCELLED, failure=failure_evidence(
                        self._request, record, "CANCELLED", CANCELLED)) from None
                time.sleep(pause)
                pause = min(pause * 2, MAX_RETRY_PAUSE_SECONDS)
                continue
            if lost_at is not None:
                gap = time.monotonic() - lost_at
                self._waited += gap
                self._deadline += gap  # time without a connection is not running time
                if isinstance(answer, dict):
                    self._watch.running(answer)
            return answer

    def _refused(self, exc: NodeClientError, record: dict[str, Any] | None) -> NodeExecutionError:
        if record is not None:
            return NodeExecutionError(exc.code, retryable=True, status=exc.status, failure=failure_evidence(
                self._request, record, "POLL_FAILED", exc.code))
        # A connection lost while sending leaves open whether the node took the job.
        terminal = "ADMISSION_UNKNOWN" if exc.code in CONNECTION_LOST else "NOT_ADMITTED"
        return NodeExecutionError(exc.code, retryable=exc.code in {"QUEUE_FULL", "NODE_TIMEOUT"}, status=exc.status,
                                  failure=failure_evidence(self._request, None, terminal, exc.code))
