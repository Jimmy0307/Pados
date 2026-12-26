# SPDX-License-Identifier: AGPL-3.0-only
"""One exclusive session: plan, approve, pause, start, verify, measure, stop, resume, receipt."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psutil  # type: ignore[import-untyped]

from pados.compute_node.backends import BackendError, LlamaCppServerBackend
from pados.execution.windows_job import ContainmentError, EndsWithParent
from pados.exclusive_inference import control, inventory, model_files, placement
from pados.exclusive_inference.config import ExclusiveConfig, ExclusiveError, program_key
from pados.operability.logfiles import LogPolicy, SegmentWriter, pump
from pados.runtime_plane.process_start import process_start

_CREATE_SUSPENDED = 0x4
_LOG_BYTES, _LOG_FILES = 10 * 1024 * 1024, 5  # of the model runtime, over all sessions
_LOG_LAG_SECONDS = 3.0
NEEDS_THE_CARD = "MODEL_NEEDS_THE_CARD"
RECEIPT_SCHEMA = "pados.exclusive-inference.receipt.v1"
_SERVER_ENV = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "HOME", "USERPROFILE", "LD_LIBRARY_PATH",
               "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
               # The CUDA driver keeps its compiled programs below it. Without it each start compiles them again: a minute, and
               # calls that fail meanwhile. On Linux it uses HOME.
               "APPDATA")  # no API key or token of this session is passed on
_PROBE_PROMPT = "Answer with one short paragraph: why must a scheduler release a lease when its owner stops?"


@dataclass(frozen=True)
class Plan:
    plan_id: str
    pause: tuple[inventory.ProcessFact, ...]
    competitors: tuple[inventory.ProcessFact, ...]
    before: inventory.Resources
    refusals: tuple[str, ...]
    memory: model_files.MemoryEstimate | None = None
    devices: placement.Devices = placement.Devices(None)

    def as_dict(self) -> dict[str, Any]:
        return {"plan_id": self.plan_id, "ready": not self.refusals, "refusals": list(self.refusals),
                "resources": self.before.as_dict(),
                # Before anything is paused: a model that does not fit now may fit after the pause, which is checked.
                "memory": self.memory.as_dict() if self.memory is not None else None,
                # What the server program answered; null: nobody asked it yet, so the part on the GPU is only an assumption.
                "devices": self.devices.as_dict(),
                "will_pause": [{"pid": item.pid, "name": item.name, "rss_mib": item.rss_mib} for item in self.pause],
                "competitors": [{"pid": item.pid, "name": item.name, "rss_mib": item.rss_mib, "uses_gpu": item.uses_gpu,
                                 "ai_runtime": item.ai_runtime, "protection": item.protection}
                                for item in self.competitors[:25]]}


def plan(config: ExclusiveConfig, store: control.StateStore,
         facts: tuple[inventory.ProcessFact, ...] | None = None, *, obstacle: str | None = None) -> Plan:
    """Read only. ``plan_id`` binds the configuration and the exact set of programs that would be paused. ``obstacle``: the
    code of what else holds the machine, such as a measurement; the start itself checks that again (``claim``)."""
    found = inventory.processes() if facts is None else facts
    targets = inventory.permitted(found, config.suspend)
    refusals = []
    if store.path.exists():
        refusals.append("EXCLUSIVE_SESSION_ACTIVE")
    if obstacle:
        refusals.append(obstacle)
    if not Path(config.runtime.executable).is_file():
        refusals.append("RUNTIME_NOT_FOUND")
    now, memory = inventory.resources(), None
    devices = placement.remembered(store.directory, Path(config.runtime.executable))
    try:
        memory = model_files.estimate(config, model_files.model_parts(Path(config.runtime.model)), now,
                                      on_card=devices.names != ())
    except ExclusiveError as exc:
        refusals.append(exc.code)
    bound = {"config": config.model_dump(mode="json"),
             "pause": sorted({program_key(item.executable or "") for item in targets})}
    digest = hashlib.sha256(json.dumps(bound, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return Plan(digest, targets, inventory.competitors(found), now, tuple(refusals), memory, devices)


def server_environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key.upper() in _SERVER_ENV}


def ask_server(config: ExclusiveConfig, store: control.StateStore) -> placement.Devices:
    """Start the configured server program once with ``--list-devices``: at a start, or when a person asks for it at the
    terminal. Never for a page and never just to show a plan."""
    executable = Path(config.runtime.executable)
    if config.runtime.gpu_layers == 0 or not executable.is_file():
        return placement.Devices(None)
    found = placement.ask_devices(executable, server_environment())
    placement.remember(store.directory, executable, found)
    return found


def _unload_ollama(config: ExclusiveConfig) -> list[str]:
    """Ask a loopback Ollama to release its loaded models. They load again on the next request."""
    if not config.unload_ollama:
        return []
    from pados.local_intelligence.benchmark import OllamaClient

    try:
        client = OllamaClient(config.ollama_endpoint, timeout=30.0)
        names = [str(item["name"]) for item in client.get("/api/ps").get("models", []) if item.get("name")]
        for name in names:
            client.unload(name)
        return names
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return []  # no Ollama is running, or it refused: nothing was changed


@dataclass
class _Sampler:
    """Memory and GPU use once a second while the model runs."""

    interval: float = 1.0
    samples: list[inventory.Resources] = field(default_factory=list)
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def __enter__(self) -> _Sampler:
        self._thread = threading.Thread(target=self._run, name="pados-exclusive-sampler", daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.samples.append(inventory.resources())

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(10)

    def summary(self) -> dict[str, Any]:
        used = [item.vram_used_mib for item in self.samples if item.vram_used_mib is not None]
        busy = [item.gpu_utilization_percent for item in self.samples if item.gpu_utilization_percent is not None]
        return {"samples": len(self.samples), "vram_used_max_mib": max(used, default=None),
                "gpu_utilization_max_percent": max(busy, default=None),
                "ram_available_min_mib": min((item.ram_available_mib for item in self.samples), default=None)}


@dataclass(frozen=True)
class RunningModel:
    endpoint: str
    model_path: str
    ready_seconds: float
    placement: placement.Placement = placement.Placement(placement.UNKNOWN, placement.NOT_SAID)


class ExclusiveSession:
    """Context manager: entering pauses and starts, leaving always stops and resumes. ``claim`` records the session with
    the function it is given, or refuses while a measurement holds the GPU (``runtime_plane.capacity.session_claim``)."""

    def __init__(self, config: ExclusiveConfig, store: control.StateStore, *, approved_plan_id: str,
                 claim: Callable[[Callable[[], control.SessionState]], control.SessionState],
                 spawn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen) -> None:
        self.config, self.store, self.approved = config, store, approved_plan_id
        self._spawn, self._claim = spawn, claim
        self._sampler = _Sampler()
        self.receipt: dict[str, Any] = {}
        self._state: control.SessionState | None = None
        self._server: subprocess.Popen[bytes] | None = None
        self._job: EndsWithParent | None = None
        self._devices = placement.Devices(None)
        self._free: inventory.Resources | None = None  # just before the load
        self._log = placement.LoadLog()

    def __enter__(self) -> RunningModel:
        planned = plan(self.config, self.store)
        if planned.refusals:
            raise ExclusiveError(planned.refusals[0])
        if planned.plan_id != self.approved:
            raise ExclusiveError("PLAN_NOT_APPROVED")  # the programs or the configuration changed since the review
        self.receipt = {"schema": RECEIPT_SCHEMA, "plan_id": planned.plan_id, "started_at": datetime.now(UTC).isoformat(),
                        "model": Path(self.config.runtime.model).name, "before": planned.before.as_dict()}
        self._state = self._claim(self.store.begin)
        try:
            self._state = control.pause_all(self.store, self._state, planned.pause)
            self.receipt["ollama_unloaded"] = _unload_ollama(self.config)
            self._check_resources()
            self._sampler.__enter__()
            running = self._start()
            self.receipt["ready_seconds"] = running.ready_seconds
            return running
        except BaseException as exc:
            self._finish(exc)
            raise

    def __exit__(self, _kind: object, exc: BaseException | None, _trace: object) -> None:
        self._finish(exc)

    def alive(self) -> bool:
        return self._server is not None and self._server.poll() is None

    def _check_resources(self) -> None:
        now = inventory.resources()
        self.receipt["after_pause"] = now.as_dict()
        if now.ram_available_mib < self.config.min_available_ram_mib:
            raise ExclusiveError("INSUFFICIENT_RAM")
        if self.config.min_free_vram_mib and (now.vram_free_mib or 0) < self.config.min_free_vram_mib:
            raise ExclusiveError("INSUFFICIENT_VRAM")
        parts = model_files.model_parts(Path(self.config.runtime.model))
        self._devices = ask_server(self.config, self.store)
        self.receipt["devices"] = self._devices.as_dict()
        memory = model_files.estimate(self.config, parts, now, on_card=self._devices.names != ())
        self.receipt["memory_estimate"] = memory.as_dict()
        if self._devices.names == () and self._needs_the_card(parts, now):
            raise ExclusiveError(NEEDS_THE_CARD)
        if not memory.fits and not self.config.accept_paging:
            raise ExclusiveError("MODEL_DOES_NOT_FIT")
        self.receipt["manifest_digest"] = model_files.verify_identity(self.config)

    def _needs_the_card(self, parts: tuple[Path, ...], now: inventory.Resources) -> bool:
        """Planned for the card of this computer, and too large for the free main memory without it. ``accept_paging`` was said
        for a model with the card; without it the whole model would come from the disk."""
        if self.config.runtime.gpu_layers == 0 or now.vram_total_mib is None \
                or model_files.estimate(self.config, parts, now, on_card=False).fits:
            return False
        return self.config.accept_paging or model_files.estimate(self.config, parts, now).fits

    def _placed(self) -> placement.Placement:
        """What the server's own log says, with what the card shows. The log can be a moment behind the server."""
        runtime, until = self.config.runtime, time.monotonic() + _LOG_LAG_SECONDS
        last: placement.Placement | None = None
        while True:
            found = self._log.placement(wanted=runtime.gpu_layers != 0, devices=self._devices,
                                        moe_on_host=bool(runtime.cpu_moe_layers))
            if (found.card_mib is not None and found == last) or time.monotonic() > until:
                break  # twice the same: nothing more is on its way
            last = found
            time.sleep(0.2)
        before, after = self._free, inventory.resources()
        growth = None if before is None or before.vram_used_mib is None or after.vram_used_mib is None \
            else after.vram_used_mib - before.vram_used_mib
        projector = 0 if runtime.projector is None else -(-Path(runtime.projector).stat().st_size // 2**20)
        found = replace(found, card_growth_mib=growth, projector_mib=projector)
        self.receipt["placement"] = found.as_dict()
        if found.place == placement.PROCESSOR_ONLY and before is not None \
                and self._needs_the_card(model_files.model_parts(Path(runtime.model)), before):
            raise ExclusiveError(NEEDS_THE_CARD)
        return found

    def _start(self) -> RunningModel:
        assert self._state is not None
        runtime = self.config.runtime
        endpoint = f"http://127.0.0.1:{runtime.port}"
        backend = LlamaCppServerBackend("exclusive", endpoint)
        if backend.health():
            raise ExclusiveError("PORT_IN_USE")
        env = server_environment()
        env = placement.with_extra(env, {**self._devices.extra, **placement.log_detail(Path(runtime.executable), env)})
        self._free = inventory.resources()
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if os.name == "nt":  # started suspended, so it cannot run before it is bound to this process's life
            flags |= _CREATE_SUSPENDED
            self._job = EndsWithParent()
        started = time.monotonic()
        try:
            self._server = self._spawn(runtime.command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, env=env, creationflags=flags,
                                       cwd=str(Path(runtime.executable).parent))
            if self._job is not None:
                self._job.adopt(self._server.pid)
        except (OSError, ContainmentError):
            raise ExclusiveError("RUNTIME_START_FAILED") from None
        if self._server.stdout is not None:  # bounded, redacted: the runtime decides how much it prints
            pump(self._server.stdout, SegmentWriter("model", LogPolicy(self.store.directory, _LOG_BYTES, _LOG_FILES)),
                 self._log.line)
        self._state = self.store.save(replace(
            self._state, server_pid=self._server.pid, server_created=process_start(psutil.Process(self._server.pid))))
        while not backend.health():
            if self._server.poll() is not None:
                raise ExclusiveError("RUNTIME_EXITED_BEFORE_READY")
            if time.monotonic() - started > runtime.ready_timeout_seconds:
                raise ExclusiveError("RUNTIME_READY_TIMEOUT")
            time.sleep(0.5)
        if not inventory.listens(psutil.Process(self._server.pid), runtime.port):
            raise ExclusiveError("RUNTIME_PORT_TAKEN_BY_ANOTHER_PROGRAM")
        ready = round(time.monotonic() - started, 2)
        served = replace(self._verify(backend, endpoint), placement=self._placed())
        self._state = self.store.save(replace(self._state, served=served))
        assert served.placement is not None
        return RunningModel(endpoint, runtime.model, ready, served.placement)

    def _end_server(self) -> bool:
        """End our own child even if its pid was never recorded."""
        if self._server is not None and self._server.poll() is None:
            self._server.kill()
        if self._job is not None:
            self._job.close()
        try:
            return self._server is None or self._server.wait(10) is not None
        except subprocess.TimeoutExpired:
            return False

    def _verify(self, backend: LlamaCppServerBackend, endpoint: str) -> control.Served:
        """Ready means: the server we started serves the configured file with the configured context."""
        try:
            state = backend.state()
        except BackendError:
            raise ExclusiveError("RUNTIME_STATE_UNVERIFIABLE") from None
        if state.model_path is None or program_key(state.model_path) != program_key(self.config.runtime.model):
            raise ExclusiveError("RUNTIME_SERVES_ANOTHER_MODEL")
        if state.context_window is None or state.context_window < self.config.runtime.context_tokens:
            raise ExclusiveError("RUNTIME_CONTEXT_MISMATCH")
        if len(state.model_ids) != 1:
            raise ExclusiveError("RUNTIME_SERVES_ANOTHER_MODEL")
        self.receipt["context_tokens"] = state.context_window
        return control.Served(endpoint, state.model_ids[0], self.config.runtime.model, state.context_window,
                              self.config.runtime.projector)

    def _finish(self, exc: BaseException | None) -> None:
        assert self._state is not None
        self._sampler.__exit__()
        self.receipt["usage"] = self._sampler.summary()
        # The record on disk is ahead of this object when pausing was interrupted; it is written before each change.
        recorded = self.store.load()
        if recorded is None or recorded.session_id != self._state.session_id:
            self._end_server()  # 'restore --force' already put everything back; that record is not ours to rewrite
            self.receipt.update(failure="SESSION_RESTORED_ELSEWHERE", restored=False)
            return
        try:
            self._state, server, complete = control.restore(self.store, recorded)
        finally:
            ended = self._end_server()
        complete = complete and ended
        failure = exc.code if isinstance(exc, ExclusiveError) else None if exc is None else type(exc).__name__
        self.receipt.update(finished_at=datetime.now(UTC).isoformat(), failure=failure, server=server,
                            restored=complete, after=inventory.resources().as_dict(),
                            paused=[{"pid": item.pid, "name": item.name, "outcome": item.outcome}
                                    for item in self._state.paused])
        self.store.finish(self._state, self.receipt, complete=complete)


def measure(running: RunningModel, *, max_tokens: int = 160, timeout: float = 300.0) -> dict[str, Any]:
    """One short generation, with the runtime's own timings. It says how fast the model is, not how good."""
    body = {"messages": [{"role": "user", "content": _PROBE_PROMPT}], "max_tokens": max_tokens, "temperature": 0.0,
            "chat_template_kwargs": {"enable_thinking": False}}
    started = time.monotonic()
    try:
        response = httpx.post(f"{running.endpoint}/v1/chat/completions", json=body, timeout=timeout, trust_env=False)
        response.raise_for_status()
        document = response.json()
        timings, content = document.get("timings") or {}, document["choices"][0]["message"].get("content") or ""
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return {"ok": False, "failure": "PROBE_CALL_FAILED"}
    return {"ok": bool(content.strip()), "wall_seconds": round(time.monotonic() - started, 2),
            "prompt_tokens_per_second": timings.get("prompt_per_second"),
            "generated_tokens_per_second": timings.get("predicted_per_second"),
            "generated_tokens": timings.get("predicted_n"), "answer_characters": len(content)}


def recover(store: control.StateStore, *, force: bool = False) -> dict[str, Any]:
    """Put back what a session that no longer runs left behind. A live session is refused unless ``force``."""
    state = store.load()
    if state is None:
        return {"status": "NOTHING_TO_RESTORE"}
    if control.owner_alive(state) and not force:
        raise ExclusiveError("EXCLUSIVE_SESSION_RUNNING")
    state, server, complete = control.restore(store, state)
    receipt = {"schema": RECEIPT_SCHEMA, "session_id": state.session_id, "recovered": True, "server": server,
               "restored": complete, "paused": [{"pid": item.pid, "name": item.name, "outcome": item.outcome}
                                                for item in state.paused]}
    store.finish(state, receipt, complete=complete)
    return {"status": "RESTORED" if complete else "RESTORE_INCOMPLETE", **receipt}
