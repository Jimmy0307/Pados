# SPDX-License-Identifier: AGPL-3.0-only
"""Start and stop the llama.cpp servers that the owner configured. PADOS ends only a server it started itself.

What may be started is fixed by the provider's ``launch`` entry, which only the terminal can write. The record of a
started server (process id and creation time) is kept beside the provider setup, so any later PADOS process can stop
exactly that server, and a process that merely has the same id is never touched. A server someone started by hand is
used like any other runtime and never stopped.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil  # type: ignore[import-untyped]

from pados.compute_node.backends import BackendError, LlamaCppServerBackend
from pados.config import Settings
from pados.connectivity.storage import atomic_write_json, read_json, store_lock
from pados.exclusive_inference import inventory, model_files
from pados.exclusive_inference.config import ExclusiveConfig, ExclusiveError, RuntimeConfig, program_key
from pados.logging_config import get_logger
from pados.providers.setup import ProviderSettings, ProvidersSetupStore, loopback_port
from pados.runtime_plane.capacity import exclusive_session_active
from pados.runtime_plane.process_start import process_start, same_process, start_or_none

_LOG = get_logger("pados.runtime_plane.lifecycle")
SCHEMA = "pados.started-runtimes.v1"
STOP_SECONDS = 20.0
_SERVER_ENV = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "HOME", "USERPROFILE", "LD_LIBRARY_PATH",
               "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")  # no key or token of PADOS reaches the server
RUNNING, STOPPED, STARTING = "RUNNING", "STOPPED", "STARTING"


class LifecycleError(Exception):
    def __init__(self, code: str, status: int = 409) -> None:
        super().__init__(code)
        self.code, self.status = code, status


@dataclass(frozen=True)
class Started:
    pid: int
    created: float
    started_at: str
    model: str  # the file name only


def _process(item: Started) -> psutil.Process | None:
    """The live process, or None when it is certainly gone. "Cannot tell" raises and is never treated as gone."""
    try:
        process = same_process(item.pid, item.created)
        return process if process is not None and process.status() != psutil.STATUS_ZOMBIE else None
    except psutil.NoSuchProcess:
        return None
    except psutil.Error:
        raise LifecycleError("RUNTIME_PROCESS_UNREADABLE") from None


def _end_tree(process: psutil.Process) -> None:
    """End the server and every program it started. Only those: each is known by its process id and creation time.

    The search is repeated after each round. On Windows a program that ended is still the parent of what it started, by
    process id. On POSIX its children get another parent at once, so the family is held still first (``_hold``).
    Not found: a program whose own parent came and went between two looks, or one that a server starts on POSIX while
    it handles the request to end. A model server does neither; programs that are not trusted run in the sandbox of
    ``dev_factory`` instead."""
    family = {process.pid: process_start(process)}
    tree = [process, *_descendants(family)]
    if os.name == "posix":
        tree = _hold(tree, family)
    for signal_ in ("terminate", "kill", "kill", "kill"):
        for item in tree:
            try:
                getattr(item, signal_)()
                if os.name == "posix":
                    item.resume()  # a held program receives the request only when it goes on
            except psutil.NoSuchProcess:
                continue
        _, alive = psutil.wait_procs(tree, timeout=STOP_SECONDS)
        tree = list({item.pid: item for item in (*alive, *_descendants(family))}.values())
        if not tree:
            return
    raise psutil.TimeoutExpired(STOP_SECONDS, process.pid)


def _hold(tree: list[psutil.Process], family: dict[int, float]) -> list[psutil.Process]:
    """Stop (SIGSTOP) every member until no new one appears: a program that is held starts no other."""
    held, new = list(tree), list(tree)
    while new:
        for item in new:
            with contextlib.suppress(psutil.NoSuchProcess):
                item.suspend()
        new = _descendants(family)
        held.extend(new)
    return held


def _alive(process: psutil.Process) -> bool:  # asked for few: on Windows the status of every program takes seconds
    try:
        return bool(process.status() != psutil.STATUS_ZOMBIE)
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True  # cannot tell: it still has to be ended


def _descendants(family: dict[int, float]) -> list[psutil.Process]:
    """Every live program whose parent is in ``family``, which grows with it: parents that ended stay in it."""
    everyone = {item: start for item in psutil.process_iter(["ppid"]) if (start := start_or_none(item)) is not None}
    found: dict[int, psutil.Process] = {}
    while True:
        new = [item for item, start in everyone.items() if item.pid not in family and item.info["ppid"] in family
               and start >= family[item.info["ppid"]] and _alive(item)]
        if not new:
            return list(found.values())
        found.update({item.pid: item for item in new})
        family.update({item.pid: everyone[item] for item in new})


def runtime_config(item: ProviderSettings) -> RuntimeConfig:
    port = loopback_port(item.endpoint)
    if item.launch is None or port is None:
        raise LifecycleError("RUNTIME_NOT_STARTED_BY_PADOS")
    launch = item.launch
    return RuntimeConfig(executable=launch.executable, model=launch.model, projector=launch.projector, port=port,
                         context_tokens=launch.context_tokens, gpu_layers=launch.gpu_layers,
                         cpu_moe_layers=launch.cpu_moe_layers, threads=launch.threads,
                         ready_timeout_seconds=launch.ready_timeout_seconds)


class RuntimeLifecycle:
    def __init__(self, settings: Settings, *, spawn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
                 resources: Callable[[], inventory.Resources] = inventory.resources,
                 exclusive: Callable[[], bool] = exclusive_session_active, margin_mib: int = 2048) -> None:
        self.directory = Path(settings.providers_setup_path).resolve().parent
        self.path = self.directory / "started-runtimes.json"
        self.setup = ProvidersSetupStore(settings.providers_setup_path)
        self._spawn, self._resources, self._exclusive, self._margin = spawn, resources, exclusive, margin_mib

    def _load(self) -> dict[str, Started]:
        if not self.path.exists():
            return {}
        try:
            document: Any = read_json(self.path)
            if document["schema"] != SCHEMA:
                raise ValueError
            return {str(key): Started(**value) for key, value in document["runtimes"].items()}
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            raise LifecycleError("STARTED_RUNTIMES_UNREADABLE", 503) from None

    def _save(self, records: dict[str, Started]) -> None:
        atomic_write_json(self.path, {"schema": SCHEMA, "runtimes": {k: asdict(v) for k, v in records.items()}})

    def provider(self, provider_id: str) -> ProviderSettings:
        item = self.setup.load().get(provider_id)
        if item is None:
            raise LifecycleError("PROVIDER_NOT_CONFIGURED", 404)
        return item

    def status(self, item: ProviderSettings) -> dict[str, Any]:
        """``managed`` says whether PADOS can start this provider; ``state`` is about a server PADOS started."""
        record = self._load().get(item.provider_id)
        running = record is not None and _process(record) is not None
        state = STOPPED if not running else RUNNING if self._answers(item) and self._serves(item) else STARTING
        return {"managed": item.launch is not None, "state": state if item.launch is not None or running else None,
                "started_at": record.started_at if running and record is not None else None,
                "model": Path(item.launch.model).name if item.launch is not None else None}

    def _serves(self, item: ProviderSettings) -> bool:
        port = loopback_port(item.endpoint)
        return port is not None and self._is_ours(item.provider_id, port)

    @staticmethod
    def _answers(item: ProviderSettings) -> bool:
        return item.endpoint is not None and LlamaCppServerBackend("pados-lifecycle", item.endpoint,
                                                                   probe_timeout=1.0).health()

    def _preflight(self, item: ProviderSettings, config: RuntimeConfig) -> None:
        if not item.enabled:
            raise LifecycleError("PROVIDER_DISABLED")
        if self._exclusive():
            raise LifecycleError("EXCLUSIVE_SESSION_ACTIVE")
        if not Path(config.executable).is_file():
            raise LifecycleError("RUNTIME_NOT_FOUND")
        if self._answers(item):
            raise LifecycleError("PORT_IN_USE")
        try:
            wanted = ExclusiveConfig.model_validate({
                "schema": "pados.exclusive-inference.config.v1", "runtime": config, "ram_margin_mib": self._margin})
            memory = model_files.estimate(wanted, model_files.model_parts(Path(config.model)), self._resources())
        except ExclusiveError as exc:
            raise LifecycleError(exc.code) from None
        if not memory.fits:
            raise LifecycleError("MODEL_DOES_NOT_FIT")

    def _refuse_while_loading(self, records: dict[str, Started]) -> None:
        """A server that still loads has not taken its memory yet, so a second start would count that memory twice."""
        for provider_id, record in records.items():
            try:
                item = self.provider(provider_id)
            except LifecycleError:
                continue  # its connection is gone from the setup file; there is no address to ask
            if _process(record) is not None and not self._answers(item):
                raise LifecycleError("ANOTHER_RUNTIME_IS_STARTING")

    def start(self, provider_id: str) -> dict[str, Any]:
        """Start the configured server and return at once; ``wait_ready`` or ``status`` tells when it answers."""
        item = self.provider(provider_id)
        config = runtime_config(item)
        self.directory.mkdir(parents=True, exist_ok=True)
        with store_lock(self.path):
            records = self._load()
            known = records.get(provider_id)
            if known is not None and _process(known) is not None:
                raise LifecycleError("RUNTIME_ALREADY_STARTED")
            self._refuse_while_loading(records)
            self._preflight(item, config)
            process = self._launch(provider_id, config)
            record = self._record(process, provider_id, records, Path(config.model).name)
        _LOG.info("runtime.started", provider_id=provider_id, model=record.model)
        return self.status(item)

    def _record(self, process: subprocess.Popen[bytes], provider_id: str, records: dict[str, Started], model: str) -> Started:
        """A server that cannot be recorded could never be stopped by PADOS, so it is ended at once."""
        try:
            record = Started(process.pid, process_start(psutil.Process(process.pid)), datetime.now(UTC).isoformat(), model)
            self._save({**records, provider_id: record})
            return record
        except (OSError, psutil.Error):
            try:
                _end_tree(psutil.Process(process.pid))
            except psutil.NoSuchProcess:
                pass
            process.wait(STOP_SECONDS)
            raise LifecycleError("RUNTIME_NOT_RECORDED", 503) from None

    def _launch(self, provider_id: str, config: RuntimeConfig) -> subprocess.Popen[bytes]:
        env = {key: value for key, value in os.environ.items() if key.upper() in _SERVER_ENV}
        # Its own group and no console: it outlives the command that started it, until PADOS is asked to stop it.
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with (self.directory / f"runtime-{provider_id}.log").open("wb") as log:
            try:
                return self._spawn(config.command(), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   env=env, creationflags=flags, start_new_session=os.name != "nt",
                                   cwd=str(Path(config.executable).parent))
            except OSError:
                raise LifecycleError("RUNTIME_START_FAILED", 502) from None

    def wait_ready(self, provider_id: str) -> dict[str, Any]:
        """Wait until the started server serves the configured file and window; otherwise stop it and say why."""
        item = self.provider(provider_id)
        config = runtime_config(item)
        deadline = time.monotonic() + config.ready_timeout_seconds
        while not self._answers(item):
            record = self._load().get(provider_id)
            if record is None or _process(record) is None:
                self.stop(provider_id)
                raise LifecycleError("RUNTIME_EXITED_BEFORE_READY", 502)
            if time.monotonic() > deadline:
                self.stop(provider_id)
                raise LifecycleError("RUNTIME_READY_TIMEOUT", 502)
            time.sleep(0.5)
        if not self._is_ours(provider_id, config.port):
            self.stop(provider_id)
            raise LifecycleError("RUNTIME_PORT_TAKEN_BY_ANOTHER_PROGRAM", 502)
        try:
            served = LlamaCppServerBackend("pados-lifecycle", item.endpoint or "").state()
        except BackendError:
            served = None
        if served is None or served.model_path is None or program_key(served.model_path) != program_key(config.model) \
                or served.context_window != config.context_tokens:
            self.stop(provider_id)
            raise LifecycleError("RUNTIME_SERVES_ANOTHER_MODEL", 502)
        return self.status(item)

    def _is_ours(self, provider_id: str, port: int) -> bool:
        """The program that listens on the port is the one PADOS started, or one that it started itself."""
        record = self._load().get(provider_id)
        process = None if record is None else _process(record)
        return process is not None and inventory.listens(process, port)

    def stop(self, provider_id: str) -> dict[str, Any]:
        """End the server PADOS started for this provider. Nothing else is ever ended."""
        with store_lock(self.path):
            records = self._load()
            record = records.get(provider_id)
            if record is None:
                raise LifecycleError("RUNTIME_NOT_STARTED_BY_PADOS")
            process = _process(record)
            if process is not None:
                try:
                    _end_tree(process)
                except psutil.NoSuchProcess:
                    pass
                except psutil.Error:
                    raise LifecycleError("RUNTIME_STOP_FAILED", 502) from None
            self._save({key: value for key, value in records.items() if key != provider_id})
        _LOG.info("runtime.stopped", provider_id=provider_id, was_running=process is not None)
        return {"state": STOPPED, "was_running": process is not None}
