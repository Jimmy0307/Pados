# SPDX-License-Identifier: AGPL-3.0-only
"""DI-1: run a pinned model engine in a separate, killable worker process. The search by meaning of the product uses it
(``pados.packs.knowledge.provider``); for the engines of this pack it stays opt-in.

The parent (``SubprocessModelBackend``) presents the same backend interface the in-process engines use
(``embed(documents, batch_size)`` / ``rerank(query, documents, batch_size)``), so it plugs into
``PinnedTextEmbedder`` / ``PinnedCrossEncoder`` as their ``factory``. Every guarantee of those engines (pin, bounds,
per-batch deadline, output validation, closed codes) still applies on top.

What the worker adds:

* **Fixed identity, no hash/load race (DI-2).** The parent materializes a private verified copy of the pinned files
  (``materialize_verified``); the worker is started with only that directory and re-verifies it against the pin
  before loading. The operator's model root is never visible to it. The ``onnx`` engine needs no copy: it reads each
  file once and loads exactly the bytes it hashed, so it is given the model folder itself.
* **A real kill.** A request that misses its deadline kills the whole worker process group; no runaway thread is
  left behind, and the next call starts a fresh worker.
* **Bounded resources.** One request at a time; request and response lines are size-limited; a watchdog kills the
  worker tree when its resident memory passes the pin's ``max_ram_mb`` (polled every 100 ms:
  ``MODEL_WORKER_MEMORY_LIMIT``). With ``os_isolation`` (the default whenever the worker is used) the kernel also
  enforces a hard ceiling a little above ``max_ram_mb`` (``worker_isolation``): on Windows a Job Object (committed
  memory of the whole tree, kill-on-close, an active-process limit sealed at READY), entered while the worker is
  still suspended; on Linux ``RLIMIT_AS`` plus ``RLIMIT_CORE = 0`` and ``RLIMIT_NOFILE``, which the worker applies
  to itself before it reads anything. An allocation the kernel refuses in Python is ``MODEL_WORKER_MEMORY_REFUSED``
  and the worker exits; one refused inside native code is ``LOCAL_MODEL_FAILED`` or ``MODEL_WORKER_EXITED``.
* **Network policy.** The worker runs with an empty environment plus ``HF_HUB_OFFLINE`` / ``TRANSFORMERS_OFFLINE``
  and thread-count variables (no proxies, tokens or user variables) and refuses Python-level connect, send-to and
  name resolution in-process before the engine is imported (defense in depth: native code bypasses it). On Linux
  ``os_isolation`` adds a seccomp filter: ``socket()`` fails for every family, also in children (kernel-enforced).
  Windows has no OS network control yet; the sealed job only stops it from starting a helper process. AppContainer
  or a firewall rule is an owner decision (``docs/packs/document_intelligence/MODEL_WORKER_ISOLATION.md``).
* **Fail closed.** Isolation that cannot be set up, or that the parent cannot confirm from outside after READY
  (job membership; ``/proc`` limits and seccomp mode), is ``MODEL_WORKER_ISOLATION_FAILED``.
* **Cleanup.** The worker is killed on close, on garbage collection and at interpreter exit (on Windows also when
  the parent's job handle closes); its private model copy is removed.

Protocol: one JSON object per line on stdin and stdout. Requests ``{"op": "embed", "texts": [...]}`` and
``{"op": "rerank", "query": ..., "texts": [...]}`` (the test engine alone also answers ``probe``); replies
``{"ok": true, "result": ...}`` or ``{"ok": false, "code": "<CLOSED_CODE>"}``. The worker never echoes input text.
"""
from __future__ import annotations

import atexit
import errno
import itertools
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import IO, Any, Final

from pados.packs.document_intelligence.local_models import LocalModelError
from pados.packs.document_intelligence.materialize import MaterializeError, discard, materialize_verified
from pados.packs.document_intelligence.model_pin import ModelPin, ModelRole
from pados.packs.document_intelligence.worker_pipe import WorkerPipe
from pados.packs.document_intelligence.worker_isolation import (
    CREATE_SUSPENDED,
    ISOLATION_FAILED,
    MEMORY_REFUSED,
    MALLOC_ARENAS,
    IsolationError,
    WindowsJob,
    apply_worker_limits,
    effective_address_space,
    expected_workers,
    linux_isolation_observed,
    memory_cap_bytes,
    resume,
    starting_processes,
    supported,
)

MAX_LINE_BYTES: Final = 32 * 1024 * 1024
WATCHDOG_INTERVAL: Final = 0.1
_IDLE_INTERVAL: Final = 1.0
_TREE_EVERY: Final = 50  # looking for new members of the tree lists every process of the computer
ORPHAN_SECONDS: Final = 1.0
ENGINES: Final = ("fastembed", "hashing-test-engine", "onnx")
HASHES_WHAT_IT_LOADS: Final = frozenset({"onnx"})
_NO_BUNDLE: Final = "-"
_LIVE: weakref.WeakSet[SubprocessModelBackend] = weakref.WeakSet()
_WORKER_EXITS: Final = (MEMORY_REFUSED, ISOLATION_FAILED, "MODEL_WORKER_IDENTITY_REFUSED")


@dataclass(frozen=True)
class WorkerEngine:
    """``bundle``: the folder of an engine that is not part of the environment, and the digest it must have."""

    kind: str
    bundle: tuple[Path, str] | None = None

    def arguments(self) -> list[str]:
        folder, digest = self.bundle if self.bundle else (_NO_BUNDLE, _NO_BUNDLE)
        return [self.kind, str(folder), digest]


# --------------------------------------------------------------------------------------------- worker side
NETWORK_REFUSAL: Final = "network disabled in the PADOS model worker"
_REFUSED_METHODS: Final = ("connect", "connect_ex", "sendto", "sendmsg")
_REFUSED_FUNCTIONS: Final = ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex",
                             "gethostbyaddr")


def _deny_network() -> None:
    """In-process refusal (defense in depth): Python-level connect, send-to and name resolution. Native code and
    the ``_socket`` type are NOT covered; on Linux the seccomp filter refuses ``socket()`` itself."""
    import socket

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError(NETWORK_REFUSAL)

    for name in _REFUSED_METHODS:
        if hasattr(socket.socket, name):
            setattr(socket.socket, name, refuse)
    for name in _REFUSED_FUNCTIONS:
        setattr(socket, name, refuse)


class _HashingEngine:
    """Deterministic test engine (no model, no dependency). Lets CI exercise the worker boundary itself."""

    def __init__(self, dimension: int) -> None:
        self.dimension = dimension

    def _directive(self, text: str) -> None:
        if text.startswith("__sleep__:"):
            time.sleep(float(text.split(":", 1)[1]))
        elif text.startswith("__alloc_mb__:"):
            _hold.append(bytes([1]) * (int(text.split(":", 1)[1]) * 1024 * 1024))  # filled, so the pages are resident
            time.sleep(5)
        elif text.startswith("__crash__"):
            os._exit(3)

    def embed(self, documents: list[str], batch_size: int) -> list[list[float]]:
        vectors = []
        for text in documents:
            self._directive(text)
            vector = [0.0] * self.dimension
            for index, char in enumerate(text):
                vector[(ord(char) + index) % self.dimension] += 1.0
            vector[0] += 1.0
            vectors.append(vector)
        return vectors

    def rerank(self, query: str, documents: list[str], batch_size: int) -> list[float]:
        terms = set(query.lower().split())
        for text in documents:
            self._directive(text)
        return [float(len(terms & set(text.lower().split()))) for text in documents]


_hold: list[bytes] = []


def _attempt(action: Any) -> str:
    try:
        action()
    except OSError as exc:
        if NETWORK_REFUSAL in str(exc):
            return "REFUSED_IN_PROCESS"
        winerror = getattr(exc, "winerror", None)
        if winerror:
            return f"REFUSED_BY_OS:WINERROR_{winerror}"
        return f"REFUSED_BY_OS:{errno.errorcode.get(exc.errno or 0, 'UNKNOWN')}"
    return "ALLOWED"


def _probe(port: int) -> dict[str, Any]:
    """Test engine only: what the worker can see and reach. Never reachable with a production engine."""
    import socket

    import _socket

    def raw_connect() -> None:
        handle = _socket.socket(socket.AF_INET, socket.SOCK_STREAM)  # the C type: no in-process refusal
        try:
            handle.settimeout(2)
            handle.connect(("127.0.0.1", port))
        finally:
            handle.close()

    def spawn() -> str:
        """Start a child (no in-process refusal there) that opens a socket: exit 0 opened, 10 refused."""
        code = "import _socket, sys\ntry:\n    _socket.socket(2, 1).close()\nexcept OSError:\n    sys.exit(10)"
        try:
            completed = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, timeout=30,
                                       check=False)
        except OSError as exc:
            return _attempt(partial(_raise, exc))
        return {0: "CHILD_SOCKET_ALLOWED", 10: "CHILD_SOCKET_REFUSED"}.get(completed.returncode,
                                                                          f"CHILD_FAILED:{completed.returncode}")

    return {"environment": sorted(os.environ),
            "offline": {name: os.environ.get(name) for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")},
            "connect": _attempt(lambda: socket.create_connection(("127.0.0.1", port), timeout=2).close()),
            "resolve": _attempt(lambda: socket.getaddrinfo("localhost", port)),
            "raw_connect": _attempt(raw_connect), "spawn": spawn()}


def _raise(exc: BaseException) -> None:
    raise exc


def _load_onnx(pin: ModelPin, directory: Path, bundle: tuple[Path, str] | None) -> Any:
    from pados.packs.document_intelligence import engine_bundle
    from pados.packs.document_intelligence.onnx_engine import onnx_embedding

    if bundle is not None:
        try:
            engine_bundle.activate(*bundle)
        except engine_bundle.EngineError as exc:
            raise LocalModelError(exc.code) from None
    return onnx_embedding(pin, directory)


def _load(engine: WorkerEngine, pin: ModelPin, directory: Path) -> Any:
    if engine.kind == "hashing-test-engine":
        return _HashingEngine(pin.dimension or 8)
    if engine.kind == "onnx":
        return _load_onnx(pin, directory, engine.bundle)
    import importlib

    arguments = {"model_name": pin.model_name, "specific_model_path": str(directory), "local_files_only": True,
                 "threads": pin.threads, "providers": ["CPUExecutionProvider"], "cuda": False, "lazy_load": False}
    if pin.role is ModelRole.EMBEDDING:
        return importlib.import_module("fastembed").TextEmbedding(**arguments)
    return importlib.import_module("fastembed.rerank.cross_encoder").TextCrossEncoder(**arguments)


def _reply(stream: IO[str], payload: dict[str, Any]) -> None:
    stream.write(json.dumps(payload, separators=(",", ":")) + "\n")
    stream.flush()


def _enter_isolation(setting: str) -> bool:
    """POSIX: the worker limits itself before it reads anything (no ``preexec_fn`` in the parent). ``setting`` is
    ``off`` or the address-space limit in bytes (which also installs the socket filter)."""
    if setting != "off" and not (setting.isdigit() and len(setting) <= 15 and int(setting) > 0):
        return False
    if sys.platform == "win32":
        return setting == "off"  # the parent placed this process in its Job Object before it ran
    try:
        apply_worker_limits(None if setting == "off" else int(setting))
    except IsolationError:
        return False
    return True


def _end_with(parent: int) -> None:
    """POSIX: end when the program that started this worker is gone, also in the middle of a computation. (On Windows
    the Job Object does it; without a computation the closed standard input does.)"""
    while os.getppid() == parent:
        time.sleep(ORPHAN_SECONDS)
    os._exit(6)


def worker_main(argv: list[str]) -> int:
    """``python -I -m <this module> <pin.json> <model dir> <engine> <engine folder or -> <its digest or -> <isolation>
    <pid of PADOS>``. Every answer carries the number of its request; what is said at the start carries 0."""
    if len(argv) != 7 or not argv[6].isdigit() or not _enter_isolation(argv[5]):
        _reply(sys.stdout, {"n": 0, "ok": False, "code": ISOLATION_FAILED})
        return 4
    if sys.platform != "win32":  # after the filter, which has to be installed by a single thread
        threading.Thread(target=_end_with, args=(int(argv[6]),), daemon=True).start()
    _deny_network()
    pin = ModelPin.model_validate_json(Path(argv[0]).read_text(encoding="utf-8"))
    directory = Path(argv[1])
    engine, bundle = argv[2], None if argv[3] == _NO_BUNDLE else (Path(argv[3]), argv[4])
    from pados.packs.document_intelligence.model_pin import verify_model_dir

    if engine not in ENGINES or (engine not in HASHES_WHAT_IT_LOADS and verify_model_dir(pin, directory) is not None):
        _reply(sys.stdout, {"n": 0, "ok": False, "code": "MODEL_WORKER_IDENTITY_REFUSED"})
        return 2
    try:
        backend = _load(WorkerEngine(engine, bundle), pin, directory)
    except MemoryError:
        _reply(sys.stdout, {"n": 0, "ok": False, "code": MEMORY_REFUSED})
        return 5
    except LocalModelError as exc:
        _reply(sys.stdout, {"n": 0, "ok": False, "code": exc.code})
        return 3
    except Exception:  # noqa: BLE001 - closed code, no engine text
        _reply(sys.stdout, {"n": 0, "ok": False, "code": "LOCAL_MODEL_FAILED"})
        return 3
    _reply(sys.stdout, {"n": 0, "ok": True, "result": {"status": "READY", "pid": os.getpid()}})
    for number, line in enumerate(sys.stdin, start=1):
        try:
            request = json.loads(line)
            texts = [str(text) for text in request["texts"]]
            if request["op"] == "embed":
                result: Any = [[float(v) for v in vector] for vector in backend.embed(texts, batch_size=len(texts))]
            elif request["op"] == "rerank":
                result = [float(s) for s in backend.rerank(str(request["query"]), texts, batch_size=len(texts))]
            elif request["op"] == "probe" and engine == "hashing-test-engine":
                result = _probe(int(request["port"]))
            else:
                raise ValueError
        except MemoryError:  # the kernel cap refused an allocation: report it, then exit (state is suspect)
            _hold.clear()
            _reply(sys.stdout, {"n": number, "ok": False, "code": MEMORY_REFUSED})
            return 5
        except Exception:  # noqa: BLE001 - closed code, no input or engine text
            _reply(sys.stdout, {"n": number, "ok": False, "code": "LOCAL_MODEL_FAILED"})
            continue
        _reply(sys.stdout, {"n": number, "ok": True, "result": result})
    return 0


# --------------------------------------------------------------------------------------------- parent side
def _worker_environment(threads: int) -> dict[str, str]:
    environment = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "OMP_NUM_THREADS": str(threads),
                   "RAYON_NUM_THREADS": str(threads), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    if sys.platform != "win32":  # glibc reserves 64 MiB of address space per thread arena; bounded under RLIMIT_AS
        environment["MALLOC_ARENA_MAX"] = str(MALLOC_ARENAS)
    for name in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH"):  # what the interpreter itself needs to start
        if name in os.environ:
            environment[name] = os.environ[name]
    return environment


class SubprocessModelBackend:
    """Parent handle of one model worker. Not thread-safe: the pinned engines already serialize calls."""

    def __init__(self, pin: ModelPin, source: Path, *, engine: str | WorkerEngine = "fastembed",
                 deadline: float | None = None, scratch: Path | None = None, os_isolation: bool = True) -> None:
        engine = WorkerEngine(engine) if isinstance(engine, str) else engine
        if engine.kind not in ENGINES:
            raise LocalModelError("MODEL_WORKER_ENGINE_UNKNOWN")
        if os_isolation and not supported():
            raise LocalModelError(ISOLATION_FAILED)
        self.pin, self.source, self.engine = pin, source, engine
        self.os_isolation = os_isolation  # False only for diagnosis: the RSS watchdog alone remains
        self._job: WindowsJob | None = None
        longest = max(0.5, pin.timeout_seconds * 0.9)  # before the deadline of the engine that waits for the answer
        self.deadline = longest if deadline is None else min(deadline, longest)
        self._scratch = scratch
        self._process: subprocess.Popen[bytes] | None = None
        self._pipe: WorkerPipe | None = None
        self._number = 0  # of the last request of this worker
        self._copy: Path | None = None
        self._killed_for: str | None = None
        self._computing, self._settled = threading.Event(), threading.Event()
        _LIVE.add(self)
        weakref.finalize(self, SubprocessModelBackend._finalize, self._state())
        self._start()  # eagerly: the engine's factory call runs under its (longer) load deadline

    def _state(self) -> dict[str, Any]:
        self._holder: dict[str, Any] = {"process": None, "pipe": None, "copy": None, "job": None}
        return self._holder

    @staticmethod
    def _finalize(holder: dict[str, Any]) -> None:
        process = holder.get("process")
        if process is not None and process.poll() is None:
            _kill(process)
        if holder.get("job") is not None:
            holder["job"].close()
        if holder.get("pipe") is not None:
            holder["pipe"].close()
        if holder.get("copy") is not None:
            discard(holder["copy"])
            _pin_file(holder["copy"]).unlink(missing_ok=True)

    @property
    def worker_pid(self) -> int | None:
        return None if self._process is None else self._process.pid

    @property
    def model_dir(self) -> Path | None:
        return self._copy

    @property
    def job(self) -> WindowsJob | None:
        """The worker's Job Object (Windows with OS isolation), for inspection."""
        return self._job

    @property
    def address_space(self) -> int | None:
        """The ``RLIMIT_AS`` the worker runs under (Linux with OS isolation)."""
        if self.os_isolation and sys.platform.startswith("linux"):
            return effective_address_space(self.pin.max_ram_mb)
        return None

    def _start(self) -> None:
        try:
            if self.engine.kind in HASHES_WHAT_IT_LOADS:
                self._copy = Path(tempfile.mkdtemp(prefix="pados-model-worker-", dir=self._scratch))  # its working folder
            else:
                self._copy = materialize_verified(self.pin, self.source, parent=self._scratch)
        except MaterializeError as exc:
            raise LocalModelError(exc.code) from None
        except OSError:
            raise LocalModelError("MODEL_WORKER_START_FAILED") from None
        self._holder["copy"] = self._copy
        try:
            self._launch(self._copy)
        except BaseException:
            self.close()  # idempotent: job handle, process and private copy never outlive a failed start
            raise

    def _launch(self, copy: Path) -> None:
        _pin_file(copy).write_text(self.pin.model_dump_json(by_alias=True), encoding="utf-8")
        options: dict[str, Any] = {}
        if sys.platform == "win32":
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            if self.os_isolation:
                options["creationflags"] |= CREATE_SUSPENDED  # nothing runs before it is inside the job
                self._job = self._isolated(lambda: WindowsJob(memory_cap_bytes(self.pin.max_ram_mb),
                                                              starting_processes()))
                self._holder["job"] = self._job
        else:
            options["start_new_session"] = True  # no preexec_fn: the worker applies its limits itself
        try:
            process = subprocess.Popen(self._command(copy), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, env=_worker_environment(self.pin.threads),
                                       cwd=str(copy), bufsize=0, **options)
        except OSError:
            raise LocalModelError("MODEL_WORKER_START_FAILED") from None
        assert process.stdin is not None and process.stdout is not None
        self._process, self._number = process, 0
        self._holder["process"] = process
        if self._job is not None:
            self._isolated(partial(_enter_job, self._job, process.pid))
        self._settled.clear()
        self._computing.set()
        self._pipe = WorkerPipe(process.stdin, process.stdout, self.pin.pin_id, MAX_LINE_BYTES, partial(self._break, process))
        self._holder["pipe"] = self._pipe
        threading.Thread(target=self._watch, args=(process,), daemon=True,
                         name=f"pados-model-worker-watchdog-{self.pin.pin_id}").start()
        ready = self._receive(None, max(self.deadline, self.pin.timeout_seconds * 5))
        if not (isinstance(ready, dict) and ready.get("status") == "READY" and isinstance(ready.get("pid"), int)):
            raise LocalModelError("MODEL_WORKER_START_FAILED")
        self._isolated(partial(self._confirm_isolation, ready["pid"]))
        self._settled.set()
        self._computing.clear()

    def _command(self, copy: Path) -> list[str]:
        address_space = self.address_space
        model = self.source if self.engine.kind in HASHES_WHAT_IT_LOADS else copy
        return [sys.executable, "-I", "-m", "pados.packs.document_intelligence.model_worker", str(_pin_file(copy)), str(model),
                *self.engine.arguments(), "off" if address_space is None else str(address_space), str(os.getpid())]

    def _isolated(self, step: Any) -> Any:
        """Run an isolation step; any failure closes the worker and is ``MODEL_WORKER_ISOLATION_FAILED``."""
        import psutil  # type: ignore[import-untyped]  # declared runtime dependency; no stubs are pinned

        try:
            return step()
        except (IsolationError, OSError, psutil.Error):
            self.close()
            raise LocalModelError(ISOLATION_FAILED) from None

    def _confirm_isolation(self, interpreter: int) -> None:
        """After READY, re-read from outside what the kernel enforces on the worker; refuse any shortfall.
        ``interpreter`` is the pid the worker reported: the process itself, or a venv launcher's only child."""
        process = self._process
        if not self.os_isolation or process is None:
            return
        if self._job is not None:
            import psutil

            root = psutil.Process(process.pid)
            tree = [root, *root.children(recursive=True)]
            if not all(self._job.contains(member.pid) for member in tree):
                raise IsolationError("PROCESS_OUTSIDE_JOB")
            members = [(member.pid, member.ppid(), member.name(), member.exe()) for member in tree]
            workers = expected_workers(root.pid, interpreter, members, os.environ.get("SYSTEMROOT", ""))
            if workers is None:
                raise IsolationError("UNEXPECTED_PROCESS_AT_READY")
            self._job.seal(workers)
        elif interpreter != process.pid or linux_isolation_observed(process.pid) != (self.address_space, "2"):
            raise IsolationError("LINUX_LIMITS_NOT_OBSERVED")

    def _break(self, process: subprocess.Popen[bytes], reason: str) -> None:
        """End a worker that does not keep to its limits. Its next answer is the reason."""
        if process is self._process:
            self._killed_for = reason
        _kill(process)

    def _watch(self, process: subprocess.Popen[bytes]) -> None:
        import psutil

        limit = self.pin.max_ram_mb * 1024 * 1024
        try:
            handle, members = psutil.Process(process.pid), []
            for turn in itertools.count():
                if process.poll() is not None:
                    return
                # The whole tree: on Windows a venv python.exe is a launcher whose child is the real interpreter.
                if turn % _TREE_EVERY == 0 or not self._settled.is_set():
                    members = handle.children(recursive=True)
                if _rss(handle, members) > limit:
                    self._break(process, "MODEL_WORKER_MEMORY_LIMIT")
                    return
                if self._computing.is_set():
                    time.sleep(WATCHDOG_INTERVAL)
                else:  # an idle worker does not grow; the kernel's own limit holds at any time
                    self._computing.wait(_IDLE_INTERVAL)
        except (psutil.Error, OSError):
            return

    def _receive(self, request: bytes | None, seconds: float) -> Any:
        """The answer to ``request``; ``seconds`` also covers handing it over."""
        assert self._pipe is not None
        try:
            line = self._pipe.ask(request, time.monotonic() + seconds)
        except TimeoutError:
            self._killed_for = "LOCAL_MODEL_TIMEOUT"
            self.close()
            raise LocalModelError("LOCAL_MODEL_TIMEOUT", retryable=True) from None
        if not line:
            code = self._killed_for or "MODEL_WORKER_EXITED"
            self.close()
            raise LocalModelError(code)
        try:
            reply = json.loads(line)
        except (ValueError, RecursionError):
            reply = None
        if (not isinstance(reply, dict) or not isinstance(reply.get("ok"), bool) or type(reply.get("n")) is not int
                or reply["n"] != self._number):
            self.close()
            raise LocalModelError("MODEL_WORKER_PROTOCOL_INVALID")
        if reply["ok"] is not True:
            code = str(reply.get("code", "LOCAL_MODEL_FAILED"))
            if code in _WORKER_EXITS:
                self.close()  # the worker exits after these: reap it now, the next call starts a fresh one
            raise LocalModelError(code if code.isupper() and len(code) <= 64 else "LOCAL_MODEL_FAILED")
        return reply.get("result")

    def _call(self, request: dict[str, Any]) -> Any:
        if self._process is None or self._process.poll() is not None:
            self.close()
            self._killed_for = None
            self._start()
        line = json.dumps(request, separators=(",", ":")).encode("ascii") + b"\n"
        if len(line) > MAX_LINE_BYTES:
            raise LocalModelError("LOCAL_MODEL_INPUT_TOO_LARGE")
        self._number += 1
        self._computing.set()
        try:
            return self._receive(line, self.deadline)
        finally:
            self._computing.clear()

    def embed(self, documents: list[str], batch_size: int) -> list[list[float]]:
        result = self._call({"op": "embed", "texts": list(documents)})
        if not isinstance(result, list):
            raise LocalModelError("MODEL_WORKER_PROTOCOL_INVALID")
        return [list(vector) for vector in result]

    def rerank(self, query: str, documents: list[str], batch_size: int) -> list[float]:
        result = self._call({"op": "rerank", "query": query, "texts": list(documents)})
        if not isinstance(result, list):
            raise LocalModelError("MODEL_WORKER_PROTOCOL_INVALID")
        return list(result)  # ``PinnedCrossEncoder`` checks each number

    def close(self) -> None:
        process, self._process = self._process, None
        self._holder["process"] = None
        if process is not None:
            _kill(process)
        job, self._job = self._job, None
        self._holder["job"] = None
        if job is not None:
            job.close()  # kill-on-close: nothing of the worker outlives its job
        pipe, self._pipe = self._pipe, None
        self._holder["pipe"] = None
        if pipe is not None:
            pipe.close()
        if self._copy is not None:
            discard(self._copy)
            _pin_file(self._copy).unlink(missing_ok=True)
            self._copy = None
            self._holder["copy"] = None


def _pin_file(copy: Path) -> Path:
    return copy.parent / f"{copy.name}.pin.json"


def _rss(root: Any, members: list[Any]) -> int:
    """Resident memory of ``root`` and ``members``; a member that exits meanwhile counts as zero."""
    import psutil

    total = root.memory_info().rss  # the root's own exit ends the watchdog (psutil.Error in the caller)
    for member in members:
        try:
            total += member.memory_info().rss
        except psutil.NoSuchProcess:
            continue
    return int(total)


def _enter_job(job: WindowsJob, pid: int) -> None:
    """Assign a worker created suspended to its job, then let it run (Windows)."""
    job.assign(pid)
    resume(pid)


def _kill(process: subprocess.Popen[bytes]) -> None:
    import psutil

    # Signal by pid only while the worker is still our unreaped child: once reaped, its pid (and, when its group is
    # empty, its group id) may already belong to an unrelated process, and a SIGKILL would land there.
    if process.poll() is None:
        try:
            parent = psutil.Process(process.pid)
            for child in parent.children(recursive=True):
                child.kill()
            parent.kill()
        except psutil.Error:
            pass
        if sys.platform != "win32":  # start_new_session: the group id is the worker's pid; reaches re-parented orphans
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


@atexit.register
def _close_all() -> None:
    for backend in list(_LIVE):
        backend.close()


def subprocess_factory(engine: str | WorkerEngine = "fastembed", *, deadline: float | None = None,
                       scratch: Path | None = None, os_isolation: bool = True) -> Any:
    """A ``factory`` for ``PinnedTextEmbedder`` / ``PinnedCrossEncoder`` that runs the model in a worker process.
    The search by meaning uses it; for the engines of this pack an operator opts in by passing it."""
    def factory(pin: ModelPin, directory: Path) -> SubprocessModelBackend:
        return SubprocessModelBackend(pin, directory, engine=engine, deadline=deadline, scratch=scratch,
                                      os_isolation=os_isolation)
    return factory


if __name__ == "__main__":
    raise SystemExit(worker_main(sys.argv[1:]))
