# SPDX-License-Identifier: AGPL-3.0-only
"""Following one node job until it ends, also across a lost connection.

The request id is fixed before the first send, and the node answers a repeated id with the job it already has. So after
a lost connection the same request is simply asked again: sending it twice cannot run it twice. The time spent waiting
for a node that stopped answering is bounded for the whole job (``reattach_seconds``).

Before each call to the node ``allowed`` is asked whether the node may still have the work. When it may not, the job is
ended there and nothing more is sent. While our own records can not be read, nothing is sent and no answer is taken: the
question is asked again, within the same bound as a lost connection, and then the job is ended on the node.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any, Protocol

from pados.compute_node.failures import NodeExecutionError, NotAllowed, RecordsAway, failure_evidence
from pados.compute_node.job_record import checked_record
from pados.compute_node.registry import NodeClient, NodeClientError
from pados.operability.database_away import DATABASE_UNAVAILABLE, database_is_away

OPEN_STATES = frozenset({"QUEUED", "RUNNING"})
CONNECTION_LOST = frozenset({"NODE_OFFLINE", "NODE_TIMEOUT"})
MAX_RETRY_PAUSE_SECONDS = 2.0
CANCELLED = "JOB_CANCELLED_BY_OWNER"

_JOB_ID = re.compile(r"[A-Za-z0-9-]{1,80}")
_ARTIFACT_ID = re.compile(r"sha256:[0-9a-f]{64}")


def _identifier(value: object, form: re.Pattern[str]) -> str:
    """An id the node chose becomes part of an address and of our records, so only its known form is taken."""
    if not isinstance(value, str) or not form.fullmatch(value):
        raise NodeExecutionError("NODE_RECEIPT_INVALID")
    return value


class JobWatch(Protocol):
    """Who is told how the job goes, and who may stop it."""

    def sending(self, request: dict[str, Any]) -> None: ...

    def running(self, record: dict[str, Any]) -> None: ...

    def waiting_for_device(self, code: str) -> None: ...

    def cancel_requested(self) -> bool: ...

    def ended_there(self) -> None: ...


class _Unwatched:
    def sending(self, request: dict[str, Any]) -> None:
        del request

    def running(self, record: dict[str, Any]) -> None:
        del record

    def waiting_for_device(self, code: str) -> None:
        del code

    def cancel_requested(self) -> bool:
        return False

    def ended_there(self) -> None:
        pass


class JobAttachment:
    def __init__(self, client: NodeClient, request: dict[str, Any], *, timeout_seconds: float, poll_interval: float,
                 reattach_seconds: float, watch: JobWatch | None = None,
                 allowed: Callable[[], object] = lambda: None) -> None:
        self._client = client
        self._request = request
        self._poll = poll_interval
        self._reattach = reattach_seconds
        self._watch = watch or _Unwatched()
        self._allowed = allowed
        self._sent = False
        self._job_id: str | None = None
        self._waited = 0.0  # all time without the node or without our records
        self._lost_at: float | None = None  # since when one of them is gone; one clock, so that no time counts twice
        self._deadline = time.monotonic() + timeout_seconds + 5

    def follow(self) -> dict[str, Any]:
        """The job's record in its final state."""
        record = self._answered(self._send, None)
        job_id = self._job_id = _identifier(record.get("job_id"), _JOB_ID)
        self._watch.running(record)
        while record.get("state") in OPEN_STATES:
            self._stop_if_cancelled(record)
            if time.monotonic() > self._deadline:
                self.stop()
                raise NodeExecutionError("JOB_TIMED_OUT", retryable=True, failure=failure_evidence(
                    self._request, record, "CLIENT_DEADLINE", "JOB_TIMED_OUT"))
            time.sleep(self._poll)
            record = self._answered(lambda: checked_record(self._client.job(job_id)), record)
        return record

    def artifact(self, artifact_id: str) -> tuple[bytes, str | None]:
        wanted = _identifier(artifact_id, _ARTIFACT_ID)
        try:
            return self._answered(lambda: self._client.artifact(wanted), None)
        except NodeExecutionError as exc:
            if exc.status in {404, 409}:
                raise NodeExecutionError("ARTIFACT_MISSING" if exc.status == 404 else "ARTIFACT_TAMPERED") from None
            raise

    def _send(self) -> dict[str, Any]:
        if not self._sent:
            self._sent = True
            self._watch.sending(self._request)
        return checked_record(self._client.execute(self._request))

    def stop(self) -> None:
        """End the job on the node and have its answer deleted. Without a confirmation the watch still says so."""
        if not self._sent:
            return
        try:
            if self._job_id is None:
                self._client.cancel_request(str(self._request["request_id"]))
            else:
                self._client.cancel(self._job_id)
        except NodeClientError as exc:
            if exc.code != "JOB_NOT_FOUND":
                return  # told later; the node also ends the job by its own time limit
        self._watch.ended_there()

    def check(self, record: dict[str, Any] | None) -> None:
        """Raises ``NotAllowed`` after ending the job on the node, when it may no longer have this work."""
        try:
            self._read(self._allowed, record)
        except RecordsAway:
            raise  # the job was ended there already
        except NotAllowed as exc:
            self.stop()
            raise NotAllowed(exc.code, failure=failure_evidence(
                self._request, record, "PERMISSION_WITHDRAWN", exc.code)) from None

    def _stop_if_cancelled(self, record: dict[str, Any] | None) -> None:
        if self._read(self._watch.cancel_requested, record):
            self.stop()
            raise self._cancelled(record)

    def _read[T](self, ask: Callable[[], T], record: dict[str, Any] | None) -> T:
        """The answer of our own records, also when the database is away for a moment."""
        mine = False
        pause = max(self._poll, 0.05)
        while True:
            try:
                answer = ask()
            except Exception as exc:
                if not isinstance(exc, RecordsAway) and not database_is_away(exc):
                    raise
                mine = self._lost() or mine
                if self._waited_out():
                    self.stop()
                    raise RecordsAway(failure=failure_evidence(
                        self._request, record, DATABASE_UNAVAILABLE, DATABASE_UNAVAILABLE)) from None
                if ask != self._watch.cancel_requested and self._cancel_known():
                    self.stop()
                    raise self._cancelled(record) from None
                pause = self._sleep(pause)
                continue
            if mine:
                self._back()
            return answer

    def _cancel_known(self) -> bool:
        """The end of this server, or of the run, is known without the database."""
        try:
            return self._watch.cancel_requested()
        except Exception as exc:
            if database_is_away(exc):
                return False
            raise

    def _cancelled(self, record: dict[str, Any] | None) -> NodeExecutionError:
        return NodeExecutionError(CANCELLED, failure=failure_evidence(self._request, record, "CANCELLED", CANCELLED))

    def _lost(self) -> bool:
        """True for the caller that starts the clock; only it may stop it."""
        started = self._lost_at is None
        if started:
            self._lost_at = time.monotonic()
        return started

    def _left(self) -> float:
        since = self._lost_at
        return self._reattach - self._waited - (0.0 if since is None else time.monotonic() - since)

    def _waited_out(self) -> bool:
        return self._left() <= 0

    def _sleep(self, pause: float) -> float:
        """Waits, but not past the bound, and gives the next pause."""
        time.sleep(max(0.0, min(pause, self._left())))
        return min(pause * 2, MAX_RETRY_PAUSE_SECONDS)

    def _back(self) -> None:
        if self._lost_at is not None:
            gap = time.monotonic() - self._lost_at
            self._lost_at = None
            self._waited += gap
            self._deadline += gap  # time without a connection is not running time

    def _answered[T](self, call: Callable[[], T], record: dict[str, Any] | None) -> T:
        mine = False
        pause = max(self._poll, 0.05)
        while True:
            self.check(record)
            try:
                answer = call()
            except NodeClientError as exc:
                mine = self._lost() or mine
                if exc.code not in CONNECTION_LOST or self._waited_out():
                    raise self._refused(exc, record) from None
                self._watch.waiting_for_device(exc.code)
                if self._read(self._watch.cancel_requested, record):
                    raise self._cancelled(record) from None
                pause = self._sleep(pause)
                continue
            if mine:
                self._back()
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
