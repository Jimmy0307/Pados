# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded child-process runner for untrusted parsing and operator-configured engine binaries.

Every capability pack and Core service that parses an untrusted document with a third-party library or runs an
engine binary goes through ``run_bounded``: a fixed argv, ``shell=False``, a minimal environment,
the input on stdin and the output drained incrementally under hard caps. Nothing is buffered without
a cap (no ``capture_output``, no ``communicate``) and no thread, timer or scheduler is created.

* POSIX: nothing is spawned by a privileged process (``isolation_refusal``: real/effective uid 0,
  or ``CAP_SYS_RESOURCE``/``CAP_SYS_ADMIN`` held, for which ``RLIMIT_NPROC`` is not enforced), and
  nothing is exec'd that fails validation (``rlimit_exec.executable_refusal``: absolute, no
  symlinked component, regular, executable, not setuid/setgid, no file capabilities; the PADOS
  interpreter is checked by its resolved file). The child is started by a plain ``subprocess.Popen``
  (``_posixsubprocess`` fork+exec in C, NO ``preexec_fn``: no Python code runs between fork and exec,
  so a multithreaded caller cannot deadlock it) in its own session (``start_new_session``). The child
  then applies its own rlimits as its first action (``rlimit_exec``): the PDF and binding workers do
  so themselves, and every other program is wrapped in the ``rlimit_exec`` launcher, which sets them
  and execs the binary. A child that cannot apply them exits without doing anything
  (``ISOLATION_UNAVAILABLE``). Every child gets ``RLIMIT_NPROC = 0`` (no process, no thread;
  there is no way to relax it). The wall-clock deadline starts BEFORE the process is spawned, so
  startup counts against it; if ``Popen`` returns after it expired the child is killed at once. It
  and the stdout/stderr caps are enforced with ``selectors``. On any overrun, and again before
  returning, the child's ORIGINAL PROCESS GROUP is SIGKILLed (``CONTAINMENT_GUARANTEE``); with no
  descendants possible, that group is the child itself. Reaping after the kill is bounded too.
* Windows: ``pados.execution.windows_job`` creates the child suspended, puts it into a Job Object
  (committed memory, user CPU time, ONE process, kill-on-close) and lowers its token to Low integrity
  before its first instruction. The PADOS interpreter is started as that one process and confirms its
  own containment before it reads anything; an engine binary is validated by ``executable_refusal``
  right before the spawn. An elevated process launches nothing. Where any of this cannot be
  established, the runner fails closed with ``ISOLATION_UNAVAILABLE``. Threads and handles are not limited there (see
  that module for the exact differences). With ``confined`` the child also runs in an AppContainer.

A worker module is launched as ``sys.executable -I -B -m <module> <limits>``; the caller names its own module and
validates what it answers. Every failure is a closed ``RunFailure``; no child stderr or exception text is ever
surfaced.
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pados.execution import rlimit_exec, windows_job
from pados.execution.rlimit_exec import (
    EXIT_EXEC_FAILED,
    EXIT_EXECUTABLE_REFUSED,
    EXIT_LIMITS_REFUSED,
    Limits,
    encode_limits,
    launcher_argv,
)

if sys.platform != "win32":
    import selectors
    import signal

# Content streams carry operators, positioning and graphics besides the text they show, so a page's
# decoded content stream may be up to this many times its decoded-text budget (and likewise in total).
CONTENT_DECODE_FACTOR = 8
REAP_SECONDS = 5.0  # after SIGKILL, how long the runner waits to reap before it returns anyway
MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_HEADER_BYTES = 64 * 1024
_CHUNK = 64 * 1024
MIB = 1024 * 1024

CONTAINMENT_GUARANTEE = "ORIGINAL_PROCESS_GROUP"  # what the group kill reaches (RLIMIT_NPROC=0: the child)


@dataclass(frozen=True)
class ProcessBudget:
    """Hard limits for one child process (all bounded; validated on construction).

    Every child also gets ``RLIMIT_NPROC = 0`` (no process, no thread); that is not configurable. The
    text, content-stream and XObject budgets bound what the PDF worker decodes (ignored by other
    programs): pypdf's own decompression limits are set from ``max_page_content_bytes`` before any
    parsing, and each page's content streams are decoded under it before text is extracted.
    """

    wall_seconds: float = 60.0
    cpu_seconds: int = 30
    memory_bytes: int = 1024 * MIB
    max_input_bytes: int = MAX_SOURCE_BYTES
    max_stdout_bytes: int = 64 * MIB
    max_stderr_bytes: int = 64 * 1024
    max_open_files: int = 32
    max_page_text_bytes: int = 8 * MIB
    max_text_bytes: int = 48 * MIB
    max_xobjects_per_page: int = 1024
    max_xobjects: int = 16_384

    def __post_init__(self) -> None:
        if not (math.isfinite(self.wall_seconds) and 0.1 <= self.wall_seconds <= 600
                and 1 <= self.cpu_seconds <= 600 and 64 * MIB <= self.memory_bytes <= 64 * 1024 ** 3
                and 1 <= self.max_input_bytes <= 1024 ** 3 and 1 <= self.max_stdout_bytes <= 256 * MIB
                and 1 <= self.max_stderr_bytes <= 16 * MIB and 16 <= self.max_open_files <= 1024
                and 1024 <= self.max_page_text_bytes <= 256 * MIB and 1024 <= self.max_text_bytes <= 1024 ** 3
                and 1 <= self.max_xobjects_per_page <= 100_000 and 1 <= self.max_xobjects <= 1_000_000):
            raise ValueError("PROCESS_BUDGET_INVALID")

    @property
    def limits(self) -> Limits:
        return Limits(memory_bytes=self.memory_bytes, cpu_seconds=self.cpu_seconds,
                      max_open_files=self.max_open_files)

    @property
    def max_page_content_bytes(self) -> int:
        """Decoded content-stream bytes per page, and pypdf's per-stream decompression cap."""
        return self.max_page_text_bytes * CONTENT_DECODE_FACTOR

    @property
    def max_content_bytes(self) -> int:
        """Decoded content-stream bytes over all pages of one call."""
        return self.max_text_bytes * CONTENT_DECODE_FACTOR


class RunFailure(StrEnum):
    START_FAILED = "START_FAILED"
    TIMEOUT = "TIMEOUT"
    STDOUT_LIMIT = "STDOUT_LIMIT"
    STDERR_LIMIT = "STDERR_LIMIT"
    RESOURCE_LIMIT = "RESOURCE_LIMIT"  # the kernel enforced an rlimit (SIGXCPU / SIGKILL / SIGXFSZ)
    DISK_FULL = "DISK_FULL"  # the disk got nearly full during the run, perhaps through another program
    ISOLATION_UNAVAILABLE = "ISOLATION_UNAVAILABLE"  # no containment here (platform, privilege), or limits refused
    EXECUTABLE_INVALID = "EXECUTABLE_INVALID"  # the exec target failed validation (before or after the spawn)


class BoundedRunError(Exception):
    """A child run that exceeded a budget or could not start (``reason`` is closed; no child text)."""

    def __init__(self, reason: RunFailure) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class BoundedRun:
    returncode: int
    stdout: bytes
    stderr_bytes: int  # stderr is counted and discarded, never surfaced


def isolation_refusal() -> str | None:
    """The explicit reason no child can be contained here, or ``None``.

    ``PRIVILEGED_ELEVATED`` / ``TOKEN_UNREADABLE`` (Windows); ``PRIVILEGED_UID`` / ``PRIVILEGED_EUID`` (uid 0);
    ``CAP_SYS_RESOURCE`` / ``CAP_SYS_ADMIN`` (Linux capability sets, for which ``RLIMIT_NPROC`` is not
    enforced); ``CAPABILITIES_UNREADABLE`` (Linux, ``/proc/self/status`` unreadable). The probe is
    ``rlimit_exec.privilege_refusal`` (its ``_identity`` and ``_proc_status`` are the test seams).
    """
    return rlimit_exec.privilege_refusal()


def minimal_environment() -> dict[str, str]:
    """No inherited variables (and so no credentials)."""
    return {}


def limits_token(budget: ProcessBudget) -> str:
    """The argv token a self-limiting child (the PDF worker) applies as its first action."""
    return encode_limits(budget.limits)


def run_bounded(argv: Sequence[str], *, stdin: bytes, env: Mapping[str, str], budget: ProcessBudget,
                self_limiting: bool = False, confined: bool = False, reads: Sequence[str] = ()) -> BoundedRun:
    """Run ``argv`` (never through a shell) under ``budget``; raise ``BoundedRunError`` on any overrun.

    ``argv[0]`` must be an absolute path. Unless ``self_limiting`` (the program is the PADOS
    interpreter and applies ``limits_token(budget)`` itself before anything else, as the PDF and
    binding workers do), the command is wrapped in the ``rlimit_exec`` launcher, and ``argv[0]`` must
    pass ``executable_refusal``. Refused before anything is spawned: a privileged process, an invalid
    exec target.

    ``confined``: for everything that reads a document. On Windows the child also runs in an AppContainer of its own: no
    network, and of the user's files only what it gets on stdin. Another program than the interpreter must then lie in a
    copy of ``contained_program``. Without a container nothing runs. On Linux the child closes itself in (``linux_boundary``): a
    worker of PADOS through ``rlimit_exec.enter_contained``, an engine through the launcher. ``reads`` names what the engine
    reads besides the folders of its own layout. Where the kernel lacks a part of it, nothing runs either.
    """
    if not argv or not os.path.isabs(argv[0]) or len(stdin) > budget.max_input_bytes + MAX_HEADER_BYTES:
        raise BoundedRunError(RunFailure.START_FAILED)
    if isolation_refusal() is not None:  # the limits would not hold: nothing is spawned
        raise BoundedRunError(RunFailure.ISOLATION_UNAVAILABLE)
    if self_limiting and argv[0] != sys.executable:
        raise BoundedRunError(RunFailure.START_FAILED)
    if (rlimit_exec.interpreter_refusal(sys.executable) is not None
            or (not self_limiting and rlimit_exec.executable_refusal(argv[0]) is not None)):
        raise BoundedRunError(RunFailure.EXECUTABLE_INVALID)
    if sys.platform == "win32":
        run = _run_windows(argv, stdin, env, budget, interpreter=self_limiting, confined=confined)
    else:
        command = list(argv) if self_limiting else launcher_argv(budget.limits, argv, reads if confined else None)
        run = _run(command, stdin, dict(env), budget)
    if run.returncode == EXIT_LIMITS_REFUSED:
        raise BoundedRunError(RunFailure.ISOLATION_UNAVAILABLE)
    if not self_limiting and run.returncode == EXIT_EXECUTABLE_REFUSED:
        raise BoundedRunError(RunFailure.EXECUTABLE_INVALID)
    if run.returncode == EXIT_EXEC_FAILED and not self_limiting:
        raise BoundedRunError(RunFailure.START_FAILED)
    return run


def readable_engine(executable: Path, folder: Path, names: Sequence[str], folders: Sequence[str]) -> tuple[Path, Path]:
    """Windows: the copies of an engine and of the named files and folders of its data that a ``confined`` child can read.
    They lie side by side."""
    from pados.execution import contained_program

    if rlimit_exec.executable_refusal(str(executable)) is not None:
        raise BoundedRunError(RunFailure.EXECUTABLE_INVALID)
    try:
        return contained_program.engine(executable), contained_program.data(folder, names, folders)
    except windows_job.ContainmentError:
        raise BoundedRunError(RunFailure.ISOLATION_UNAVAILABLE) from None


def _run_windows(argv: Sequence[str], stdin: bytes, env: Mapping[str, str], budget: ProcessBudget, *,
                 interpreter: bool, confined: bool) -> BoundedRun:
    """The Job Object runner; the parent applies every limit before the child's first instruction."""
    from pados.execution.app_container import boundary
    from pados.execution.contained_program import with_repair

    def once() -> windows_job.ContainedRun:
        with boundary(argv, env, interpreter=interpreter, confined=confined) as (command, environment, launch):
            return windows_job.run_contained(
                command, stdin=stdin, env=environment, limits=rlimit_exec.job_limits(budget.limits),
                wall_seconds=budget.wall_seconds, max_stdout_bytes=budget.max_stdout_bytes,
                max_stderr_bytes=budget.max_stderr_bytes, clock=_clock, launch=launch)

    try:
        run = with_repair(once) if confined else once()
    except windows_job.ContainmentError:
        raise BoundedRunError(RunFailure.ISOLATION_UNAVAILABLE) from None
    if run.failure is not None:
        raise BoundedRunError(RunFailure(run.failure.value))
    return BoundedRun(run.returncode if run.returncode is not None else 1, run.stdout, run.stderr_bytes)


_clock = time.monotonic  # the runner's clock (a test seam; never the global time module)

if sys.platform != "win32":
    _RESOURCE_SIGNALS = frozenset({-signal.SIGXCPU, -signal.SIGKILL, -signal.SIGXFSZ})

    def _start(argv: list[str], env: dict[str, str]) -> subprocess.Popen[bytes] | None:
        """Plain fork+exec (no ``preexec_fn``); limits are applied by the child itself."""
        try:
            return subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    shell=False, env=env, close_fds=True, start_new_session=True)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def _kill_group(proc: subprocess.Popen[bytes]) -> None:
        """SIGKILL the child's original process group (the containment guarantee), then the child."""
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        if proc.poll() is None:  # the group kill failed: at least the child itself must not survive
            proc.kill()

    def _drain(proc: subprocess.Popen[bytes], stdin: bytes, budget: ProcessBudget, deadline: float,
               stdout: bytearray) -> tuple[RunFailure | None, int]:
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        stderr_bytes, offset = 0, 0
        view = memoryview(stdin)
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ, "out")
            selector.register(proc.stderr, selectors.EVENT_READ, "err")
            if stdin:
                os.set_blocking(proc.stdin.fileno(), False)
                selector.register(proc.stdin, selectors.EVENT_WRITE, "in")
            else:
                proc.stdin.close()
            while selector.get_map():
                remaining = deadline - _clock()
                if remaining <= 0:
                    return RunFailure.TIMEOUT, stderr_bytes
                for key, _ in selector.select(remaining):
                    if key.data == "in":
                        try:
                            offset += os.write(key.fd, view[offset:offset + _CHUNK])
                        except BlockingIOError:
                            continue
                        except (BrokenPipeError, OSError):
                            offset = len(view)  # the child closed its stdin; it decides what that means
                        if offset >= len(view):
                            selector.unregister(key.fileobj)
                            proc.stdin.close()
                        continue
                    room = (budget.max_stdout_bytes - len(stdout) if key.data == "out"
                            else budget.max_stderr_bytes - stderr_bytes)
                    chunk = os.read(key.fd, min(_CHUNK, room + 1))
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    if key.data == "out":
                        stdout.extend(chunk)
                        if len(stdout) > budget.max_stdout_bytes:
                            return RunFailure.STDOUT_LIMIT, stderr_bytes
                    else:
                        stderr_bytes += len(chunk)
                        if stderr_bytes > budget.max_stderr_bytes:
                            return RunFailure.STDERR_LIMIT, stderr_bytes
        return None, stderr_bytes

    def _run(argv: list[str], stdin: bytes, env: dict[str, str], budget: ProcessBudget) -> BoundedRun:
        deadline = _clock() + budget.wall_seconds  # BEFORE the spawn: startup counts against it
        proc = _start(argv, env)
        if proc is None:
            raise BoundedRunError(RunFailure.START_FAILED)
        stdout = bytearray()
        failure: RunFailure | None = None
        stderr_bytes = 0
        try:
            if _clock() >= deadline:  # Popen itself outlived the budget: kill at once, write nothing
                failure = RunFailure.TIMEOUT
            else:
                failure, stderr_bytes = _drain(proc, stdin, budget, deadline, stdout)
            if failure is None:
                try:
                    proc.wait(timeout=max(0.0, deadline - _clock()))
                except subprocess.TimeoutExpired:
                    failure = RunFailure.TIMEOUT
        finally:
            _kill_group(proc)  # on overrun AND on success: nothing left in the original group survives
            try:  # bounded: a child stuck in uninterruptible kernel sleep is reaped later by subprocess
                proc.wait(timeout=REAP_SECONDS)
            except subprocess.TimeoutExpired:
                failure = failure or RunFailure.TIMEOUT
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()
        if failure is not None:
            raise BoundedRunError(failure)
        if proc.returncode in _RESOURCE_SIGNALS:
            raise BoundedRunError(RunFailure.RESOURCE_LIMIT)
        return BoundedRun(proc.returncode, bytes(stdout), stderr_bytes)


__all__ = ["CONTAINMENT_GUARANTEE", "CONTENT_DECODE_FACTOR", "MAX_HEADER_BYTES", "MAX_SOURCE_BYTES", "BoundedRun",
           "BoundedRunError", "ProcessBudget", "RunFailure", "isolation_refusal", "limits_token",
           "minimal_environment", "run_bounded"]
