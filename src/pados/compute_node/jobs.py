# SPDX-License-Identifier: AGPL-3.0-only
"""Node-local job lifecycle and resource bounds.

Local execution state only: QUEUED -> RUNNING -> SUCCEEDED | FAILED |
CANCELLED | TIMED_OUT. The node manages only its own capacity (concurrency,
queue depth, timeout, input budget); it never schedules work elsewhere.

With a journal (``journal.py``) an ended job still answers after a restart, and
a job that was open when the node stopped answers INTERRUPTED.

The text of the work does not stay: the input is dropped when the job ended, the
answer when the home computer confirmed that it has it, cancelled the job, or
after ``answer_seconds``. The record (ids, states, digests) stays longer.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pados.compute_node.artifacts import ArtifactStore
from pados.compute_node.backends import STOPPABLE_CALL, BackendError, BackendOutput, InferenceBackend
from pados.compute_node.identity import record_mac
from pados.compute_node.journal import CANCELLED_SECONDS, MAX_CANCELLED, JobJournal, JournalEntry, request_sha256
from pados.compute_node.line_stream import CANCELLED, CancelToken
from pados.compute_node.manifest import (
    NODE_RUNTIME_VERSION,
    ModelAvailability,
    ModelManifest,
    NodeCapability,
    NodeLimits,
    NodeLoad,
)
from pados.enterprise.classification import DataClassification
from pados.logging_config import get_logger
from pados.resources.capability_profile import ExecutionConfig


class JobState(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    INTERRUPTED = "INTERRUPTED"  # the node stopped while the job was open; only ever read back from the journal


TERMINAL = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.TIMED_OUT,
                      JobState.INTERRUPTED})
MAX_JOBS_IN_MEMORY = 500
ANSWER_SECONDS = 3600.0  # as long as a home computer can be set to wait for a lost device
SWEEP_SECONDS = 60.0


class ExecuteRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: str = Field(min_length=1, max_length=120)
    work_package_id: str = Field(min_length=1, max_length=160)
    run_id: str = Field(min_length=1, max_length=80)
    capability: NodeCapability
    model_id: str = Field(min_length=1, max_length=300)
    classification: DataClassification
    inputs: list[dict[str, Any]] = Field(min_length=1)
    output_path: str = Field(min_length=1, max_length=240)
    max_output_tokens: int | None = Field(default=None, ge=1)
    timeout_seconds: float | None = Field(default=None, gt=0)
    # The measured execution configuration the caller bound (generic; the backend translates or refuses it).
    execution: ExecutionConfig | None = None

    @property
    def output_budget(self) -> int | None:
        return self.execution.max_output_tokens if self.execution is not None else self.max_output_tokens


class NodeRejection(RuntimeError):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class Job:
    job_id: str
    request: ExecuteRequest
    model: ModelManifest
    created_at: str
    created_monotonic: float
    input_sha256: str
    request_sha256: str
    input_items: int
    manifest_hash: str
    state: JobState = JobState.QUEUED
    started_at: str | None = None
    finished_at: str | None = None
    queue_delay_ms: float | None = None
    inference_ms: float | None = None
    error_code: str | None = None
    error_detail: dict[str, Any] = field(default_factory=dict)  # bounded counters/labels only (BackendError.detail)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    runtime: dict[str, Any] = field(default_factory=dict)
    stop: CancelToken = field(default_factory=CancelToken)  # hangs up on the model when the job ends before its call


class JobManager:
    def __init__(
        self, *, node_id: str, limits: NodeLimits, store: ArtifactStore,
        backends: Mapping[str, InferenceBackend], credential: str,
        models: Callable[[], list[ModelManifest]], manifest_hash: Callable[[], str],
        privacy_class: DataClassification, capabilities: frozenset[NodeCapability],
        journal: JobJournal | None = None, answer_seconds: float = ANSWER_SECONDS,
    ) -> None:
        self.node_id = node_id
        self.limits = limits
        self.store = store
        self.backends = dict(backends)
        self._credential = credential
        self._models = models
        self._manifest_hash = manifest_hash
        self.privacy_class = privacy_class
        self.capabilities = capabilities
        self._jobs: dict[str, Job] = {}
        self._by_request: dict[str, str] = {}
        self._answer_gone: set[str] = set()
        self._journal = journal
        # Requests that were cancelled before they were admitted, and when: the order to stop can overtake the request, and
        # the same request can be sent once more, also after a restart of this node.
        self._cancelled_early: dict[str, float] = {} if journal is None else journal.cancelled()
        # Jobs of an earlier run of this node, by request id: their final records, without the request text.
        self._earlier: dict[str, JournalEntry] = {} if journal is None else {
            entry.request_id: entry for entry in journal.load(now=_now())}
        self._answer_seconds = answer_seconds
        self._lock = threading.RLock()
        # Admitted jobs whose worker call has not yet returned. Capacity is reserved here at admission, not
        # inferred from job states: a worker thread that has not been scheduled yet (QUEUED) or is still busy
        # after a cancel/timeout (terminal state, live thread) occupies a slot all the same.
        self._occupied = 0
        self._executor = ThreadPoolExecutor(max_workers=limits.max_concurrent_jobs, thread_name_prefix="pados-lcn")
        self._stopped = threading.Event()
        self.sweep()
        threading.Thread(target=self._sweeping, name="pados-lcn-sweep", daemon=True).start()

    # -- what does not stay ----------------------------------------------------
    def sweep(self) -> None:
        """Delete answers nobody fetched in time, also those of an earlier run, and old journal entries."""
        try:
            self.store.delete_older_than(self._answer_seconds)
            if self._journal is not None:
                self._journal.prune()
        except OSError as exc:
            get_logger("pados.compute_node").error("node.sweep_failed", error=type(exc).__name__)

    def _sweeping(self) -> None:
        while not self._stopped.wait(min(SWEEP_SECONDS, self._answer_seconds)):
            self.sweep()

    def received(self, job_id: str) -> dict[str, Any]:
        """The home computer has the answer. The record still says what the answer was, by its digest."""
        record = self.get(job_id)
        self._delete_answer(job_id, record)
        return {"job_id": job_id, "answer": "DELETED"}

    def _delete_answer(self, job_id: str, record: Mapping[str, Any]) -> None:
        """Equal answers of two jobs are one file: it goes when the last of them does not need it any more."""
        with self._lock:
            self._answer_gone.add(job_id)
            needed = {item["sha256"] for job in self._jobs.values() if job.job_id not in self._answer_gone
                      for item in job.artifacts}
            needed |= {item["sha256"] for entry in self._earlier.values() if entry.job_id not in self._answer_gone
                       for item in entry.record.get("artifacts") or []}
            for item in record.get("artifacts") or []:
                if item["sha256"] not in needed:
                    self.store.delete(str(item["sha256"]))

    # -- admission -----------------------------------------------------------
    def submit(self, request: ExecuteRequest) -> dict[str, Any]:
        with self._lock:
            answered = self._answered_unlocked(request)
        if answered is not None:
            return answered
        if request.capability not in self.capabilities:
            raise NodeRejection("CAPABILITY_NOT_ENABLED", 403)
        if not self.privacy_class.permits(request.classification):
            raise NodeRejection("CLASSIFICATION_ABOVE_NODE_CEILING", 403)
        model = next((m for m in self._models() if m.model_id == request.model_id), None)
        if model is None:
            raise NodeRejection("MODEL_NOT_ADVERTISED", 404)
        if model.availability is not ModelAvailability.AVAILABLE:
            raise NodeRejection(f"MODEL_{model.availability.value}", 409)
        if request.capability not in model.tasks:
            raise NodeRejection("MODEL_CAPABILITY_MISMATCH", 400)
        if not model.privacy_class.permits(request.classification):
            raise NodeRejection("CLASSIFICATION_ABOVE_MODEL_CEILING", 403)
        if len(request.inputs) > self.limits.max_batch_items:
            raise NodeRejection("BATCH_TOO_LARGE", 413)
        encoded = json.dumps(request.inputs, sort_keys=True, ensure_ascii=False)
        if len(encoded) > self.limits.max_input_chars:
            raise NodeRejection("INPUT_BUDGET_EXCEEDED", 413)
        if (request.timeout_seconds or 0) > self.limits.max_timeout_seconds:
            raise NodeRejection("TIMEOUT_ABOVE_NODE_LIMIT", 400)
        if request.execution is not None and request.max_output_tokens is not None \
                and request.max_output_tokens != request.execution.max_output_tokens:
            raise NodeRejection("EXECUTION_CONFIG_BUDGET_CONFLICT", 400)
        if (request.output_budget or 0) > self.limits.max_output_tokens:
            raise NodeRejection("OUTPUT_BUDGET_EXCEEDED", 413)
        with self._lock:
            # Idempotency and admission decide under one lock: a concurrent duplicate either replays the job
            # admitted first or is refused; it can never be acknowledged without its own reservation.
            answered = self._answered_unlocked(request)
            if answered is not None:
                return answered
            if self._load_unlocked().saturated:
                raise NodeRejection("QUEUE_FULL", 429)
            job = Job(job_id=f"job-{uuid.uuid4()}", request=request, model=model, created_at=_now(),
                      created_monotonic=time.monotonic(),
                      input_sha256=hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
                      request_sha256=request_sha256(request.model_dump(mode="json")), input_items=len(request.inputs),
                      manifest_hash=self._manifest_hash())
            try:
                self._remember(job)  # before the acknowledgement: an admitted job is never forgotten
            except OSError:
                raise NodeRejection("NODE_JOURNAL_UNAVAILABLE", 503) from None
            self._occupied += 1
            self._forget_oldest_unlocked()
            self._jobs[job.job_id] = job
            self._by_request[request.request_id] = job.job_id
        try:
            self._executor.submit(self._occupy, job.job_id)
        except BaseException:
            self._release()
            raise
        return self._record(job)

    def _answered_unlocked(self, request: ExecuteRequest) -> dict[str, Any] | None:
        """The record of the job this request id already has, from this run of the node or an earlier one. A request that was
        cancelled before it got here is refused: the home computer was told that it is over."""
        if request.request_id in self._cancelled_early:
            raise NodeRejection("REQUEST_CANCELLED", 409)
        replay = self._replay_unlocked(request)
        if replay is not None:
            return self._record(replay)
        earlier = self._earlier.get(request.request_id)
        if earlier is None:
            return None
        if earlier.request_sha256 != request_sha256(request.model_dump(mode="json")):
            raise NodeRejection("REQUEST_ID_CONFLICT", 409)
        return self._signed(earlier.record)

    def _remember(self, job: Job) -> None:
        if self._journal is not None:
            self._journal.write(JournalEntry(job.request.request_id, job.request_sha256, self._facts(job)))

    def _remember_end(self, job: Job) -> None:
        """A disk error here must not turn a finished job into a failed one; after a restart it would be INTERRUPTED."""
        try:
            self._remember(job)
        except OSError:
            get_logger("pados.compute_node").error("node.journal.write_failed", job_id=job.job_id)

    def _forget_oldest_unlocked(self) -> None:
        """Bound the memory of a node that runs for months; ended jobs stay readable from the journal."""
        if len(self._jobs) < MAX_JOBS_IN_MEMORY:
            return
        ended = next((job for job in self._jobs.values() if job.state in TERMINAL), None)
        if ended is None:
            return
        self._jobs.pop(ended.job_id)
        self._by_request.pop(ended.request.request_id, None)
        self._earlier[ended.request.request_id] = JournalEntry(
            ended.request.request_id, ended.request_sha256, self._facts(ended))
        if len(self._earlier) > MAX_JOBS_IN_MEMORY:
            self._answer_gone.discard(self._earlier.pop(next(iter(self._earlier))).job_id)

    def _replay_unlocked(self, request: ExecuteRequest) -> Job | None:
        """The job already admitted for this request id, if any. Replaying is allowed only for the identical
        request: a different request reusing the id is refused instead of being answered with another job."""
        existing = self._by_request.get(request.request_id)
        if existing is None:
            return None
        job = self._jobs[existing]
        if job.request_sha256 != request_sha256(request.model_dump(mode="json")):
            raise NodeRejection("REQUEST_ID_CONFLICT", 409)
        return job

    def _occupy(self, job_id: str) -> None:
        try:
            self._run(job_id)
        finally:
            with self._lock:  # the text of the work is needed no more; its digest answers a repeated request
                job = self._jobs.get(job_id)
                if job is not None and job.state in TERMINAL:
                    job.request = job.request.model_copy(update={"inputs": []})
            self._release()

    def _release(self) -> None:
        with self._lock:
            self._occupied -= 1

    # -- lifecycle -------------------------------------------------------------
    def _run(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
            if job.state is not JobState.QUEUED:
                return
            job.state = JobState.RUNNING
            job.started_at = _now()
            job.queue_delay_ms = round((time.monotonic() - job.created_monotonic) * 1000, 3)
        timeout = job.request.timeout_seconds or self.limits.default_timeout_seconds
        timer = threading.Timer(timeout, self._expire, args=(job_id,))
        timer.daemon = True
        timer.start()
        started = time.monotonic()
        try:
            backend = self.backends[job.model.backend]
            outputs = self._outputs(job, backend, timeout)
        except BackendError as exc:
            self._finish(job_id, JobState.FAILED, error=exc.code, detail=exc.detail)
            return
        except TypeError:
            # a backend without measured-configuration support cannot run a bound job (fail closed, named code)
            self._finish(job_id, JobState.FAILED, error="EXECUTION_CONFIG_UNSUPPORTED_BY_BACKEND"
                         if job.request.execution is not None else "NODE_INTERNAL_ERROR")
            return
        except Exception:  # noqa: BLE001 - never leak backend text; the code is enough
            self._finish(job_id, JobState.FAILED, error="NODE_INTERNAL_ERROR")
            return
        finally:
            timer.cancel()
        if outputs is None:
            return  # cancelled or timed out between two inputs
        try:
            self._store(job, outputs, round((time.monotonic() - started) * 1000, 3))
        except Exception as exc:  # noqa: BLE001 - a full disk, or a text that is no text: the job must end all the same
            get_logger("pados.compute_node").error("node.answer_not_stored", job_id=job_id, error=type(exc).__name__)
            self._finish(job_id, JobState.FAILED, error="ANSWER_NOT_STORED")

    def _store(self, job: Job, outputs: list[BackendOutput], elapsed: float) -> None:
        if len(outputs) == 1:
            payload = outputs[0].content.encode("utf-8")
            media = "text/markdown" if job.request.output_path.endswith(".md") else (
                "application/json" if job.request.capability is not NodeCapability.LOCAL_INFERENCE else "text/plain")
        else:
            payload = "".join(json.dumps({"index": i, "output": o.content}, ensure_ascii=False) + "\n"
                              for i, o in enumerate(outputs)).encode("utf-8")
            media = "application/x-ndjson"
        with self._lock:
            if job.state is not JobState.RUNNING:
                return  # cancelled or timed out: the late result is discarded
            ref = self.store.put(payload, media_type=media, path=job.request.output_path)
            job.artifacts = [ref.as_dict()]
            job.runtime = {**outputs[0].runtime, "items": len(outputs)}
            job.inference_ms = elapsed
            job.state = JobState.SUCCEEDED
            job.finished_at = _now()
            self._remember_end(job)

    def _outputs(self, job: Job, backend: InferenceBackend, timeout: float) -> list[BackendOutput] | None:
        """One call per input. None when the job was ended meanwhile: no further input is given to the model then."""
        # ``execution`` is passed only when bound, so a backend without measured-configuration support keeps
        # working for unbound jobs and fails (closed) for bound ones.
        bound: dict[str, Any] = {} if job.request.execution is None else {"execution": job.request.execution}
        outputs: list[BackendOutput] = []
        told = STOPPABLE_CALL.set(job.stop)
        try:
            for index, item in enumerate(job.request.inputs):
                with self._lock:
                    if job.state is not JobState.RUNNING:
                        return None
                outputs.append(backend.run(
                    job.request.capability, job.model.backend_model, item,
                    max_output_tokens=job.request.output_budget or self.limits.max_output_tokens,
                    timeout_seconds=timeout, **bound, **_gateway_call(backend, job.request, index), **_gateway_stop(backend, job.stop)))
        finally:
            STOPPABLE_CALL.reset(told)
        return outputs

    def _expire(self, job_id: str) -> None:
        self._finish(job_id, JobState.TIMED_OUT, error="JOB_TIMEOUT")

    def _finish(self, job_id: str, state: JobState, *, error: str | None = None,
                detail: dict[str, Any] | None = None) -> None:
        with self._lock:
            job = self._jobs[job_id]
            if job.state in TERMINAL:
                return
            job.state = state
            job.error_code = error
            job.error_detail = dict(detail or {})
            job.finished_at = _now()
            job.stop.cancel()
            self._remember_end(job)

    def _earlier_record(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            found = next((entry for entry in self._earlier.values() if entry.job_id == job_id), None)
        if found is None:
            raise NodeRejection("JOB_NOT_FOUND", 404)
        return self._signed(found.record)

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            record = self._earlier_record(job_id)  # it ended before this node started: there is nothing to stop
        else:
            self._finish(job_id, JobState.CANCELLED, error="CANCELLED_BY_REQUEST")
            record = self._record(job)
        self._delete_answer(job_id, record)  # it had ended already, and nobody will fetch what it made
        return record

    def cancel_request(self, request_id: str) -> dict[str, Any]:
        """Cancel by the request id, for a computer that never learned the job id."""
        with self._lock:
            job_id = self._by_request.get(request_id)
            earlier = self._earlier.get(request_id)
            if job_id is None and earlier is None:
                # The answer stays the one that home computers of every version take for "it is over"; this makes it true.
                self._remember_cancelled_unlocked(request_id)
                raise NodeRejection("JOB_NOT_FOUND", 404)
        return self.cancel(job_id if job_id is not None else earlier.job_id if earlier is not None else "")

    def _remember_cancelled_unlocked(self, request_id: str) -> None:
        """None is forgotten while its request can still come. What can not be remembered is not confirmed: the home computer
        then says that it does not know, and asks again."""
        now = time.time()
        kept = {name: at for name, at in self._cancelled_early.items() if now - at < CANCELLED_SECONDS}
        if request_id not in kept and len(kept) >= MAX_CANCELLED:
            raise NodeRejection("TOO_MANY_CANCELLED", 429)
        self._cancelled_early = {**kept, request_id: now}
        try:
            if self._journal is not None:
                self._journal.write_cancelled(self._cancelled_early)
        except OSError:
            raise NodeRejection("NODE_JOURNAL_UNAVAILABLE", 503) from None

    def get(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
        return self._earlier_record(job_id) if job is None else self._record(job)

    def load(self) -> NodeLoad:
        with self._lock:
            return self._load_unlocked()

    def _load_unlocked(self) -> NodeLoad:
        """Slot occupancy: ``running`` counts held worker slots, ``queued`` the reservations waiting for one."""
        running = min(self._occupied, self.limits.max_concurrent_jobs)
        return NodeLoad(running=running, queued=self._occupied - running,
                        max_concurrent_jobs=self.limits.max_concurrent_jobs,
                        max_queue_depth=self.limits.max_queue_depth)

    def _record(self, job: Job) -> dict[str, Any]:
        return self._signed(self._facts(job))

    def _signed(self, facts: dict[str, Any]) -> dict[str, Any]:
        return {**facts, "record_mac": record_mac(self._credential, facts)}

    def _facts(self, job: Job) -> dict[str, Any]:
        with self._lock:
            return {
                "job_id": job.job_id, "node_id": self.node_id, "state": job.state.value,
                "request_id": job.request.request_id, "work_package_id": job.request.work_package_id,
                "run_id": job.request.run_id, "capability": job.request.capability.value,
                "model_id": job.model.model_id, "classification": job.request.classification.value,
                "input_sha256": job.input_sha256, "input_items": job.input_items,
                "output_path": job.request.output_path, "created_at": job.created_at,
                "started_at": job.started_at, "finished_at": job.finished_at,
                "queue_delay_ms": job.queue_delay_ms, "inference_ms": job.inference_ms,
                "error_code": job.error_code, "error_detail": dict(job.error_detail),
                "execution": None if job.request.execution is None else job.request.execution.model_dump(mode="json"),
                "artifacts": list(job.artifacts), "runtime": dict(job.runtime),
                "manifest_hash": job.manifest_hash, "node_runtime_version": NODE_RUNTIME_VERSION,
            }

    def shutdown(self) -> None:
        self._stopped.set()
        self._executor.shutdown(wait=False, cancel_futures=True)


def _gateway_call(backend: Any, request: ExecuteRequest, index: int) -> dict[str, Any]:
    """A backend that enforces data classification itself (the enterprise gateway) gets the job's classification and
    a stable per-item idempotency key; every other backend keeps its call shape."""
    if not getattr(backend, "enforces_classification", False):
        return {}
    return {"classification": request.classification, "idempotency_key": f"{request.request_id}:{index}"}


def _gateway_stop(backend: Any, stop: CancelToken) -> dict[str, Any]:
    """A gateway has its own connection and may ask several times. So it looks at the end of the job before each attempt, and
    while it waits for the next one."""
    if not getattr(backend, "enforces_classification", False):
        return {}

    def go_on(wait: float = 0.0) -> None:
        if stop.wait(wait):
            raise BackendError(stop.reason or CANCELLED)

    return {"before_send": go_on, "pause": go_on}
