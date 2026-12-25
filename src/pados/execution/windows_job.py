# SPDX-License-Identifier: AGPL-3.0-only
"""Kernel-enforced containment for one untrusted child process on Windows (R19-3, OWNER-WIN-JOB).

``run_contained`` is the Windows counterpart of the POSIX rlimit runners (the OCR pack's bounded runner and
``pados.corpus.pdf_isolation``). The child is created SUSPENDED and without a console, and before
it executes its first instruction the parent:

1. assigns it to a fresh Job Object whose limits are set and READ BACK: committed memory
   (``JOB_MEMORY``), user-mode CPU time (``JOB_TIME``), exactly one process (``ACTIVE_PROCESS``: the child can
   start nothing), ``KILL_ON_JOB_CLOSE`` (the parent closing its handle, or dying, ends the child) and
   ``DIE_ON_UNHANDLED_EXCEPTION`` (no error dialog keeps a crashed child alive); breakaway is not permitted;
2. lowers its primary token to LOW integrity, so mandatory integrity control denies it write access to every
   object that is not itself labelled Low (the closest equivalent of ``RLIMIT_FSIZE = 0``).

Only then is it resumed. If any step fails, the child is terminated without having run. A child that is the
PADOS interpreter verifies its own containment first (``self_contained``) and exits if it does not hold.

Differences from the POSIX runner, stated rather than hidden: threads and handles are not counted; kernel-mode
CPU time is bounded only by the wall-clock deadline; a Low-integrity process can still READ what the user can
read, can write to Low-labelled locations (``AppData\\LocalLow``) and has network access. Document workers and Tesseract
therefore start in an AppContainer as well (``app_container.one_run``), which takes all three away.

Standard library only: the contained child imports this module before it parses anything.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import IO, Any, Final, Protocol

from pados.execution.write_limit import CHECK_SECONDS, disk_full, free_space, wrote_too_much

CREATE_SUSPENDED: Final = 0x00000004
DETACHED_PROCESS: Final = 0x00000008  # no console, so no conhost.exe beside the child
CREATE_NEW_PROCESS_GROUP: Final = 0x00000200
REAP_SECONDS: Final = 5.0
LOW_INTEGRITY_RID: Final = 0x1000
SINGLE_PROCESS: Final = 1

_JOB_TIME, _ACTIVE_PROCESS, _JOB_MEMORY = 0x4, 0x8, 0x200
_DIE_ON_UNHANDLED_EXCEPTION, _BREAKAWAY_OK, _SILENT_BREAKAWAY_OK, _KILL_ON_JOB_CLOSE = 0x400, 0x800, 0x1000, 0x2000
_REQUIRED_FLAGS: Final = (_JOB_TIME | _ACTIVE_PROCESS | _JOB_MEMORY | _DIE_ON_UNHANDLED_EXCEPTION
                          | _KILL_ON_JOB_CLOSE)
_ACCOUNTING_AND_IO, _EXTENDED_LIMIT, _UI_LIMITS = 8, 9, 4
# No clipboard, no handle of another program's windows, no change of the desktop, the display or the settings, no sign-out.
_UI_ALL: Final = 0xFF
_PROCESS_TERMINATE, _PROCESS_SET_QUOTA, _PROCESS_QUERY = 0x0001, 0x0100, 0x0400
_TOKEN_QUERY, _TOKEN_ADJUST_DEFAULT = 0x0008, 0x0080
_TOKEN_ELEVATION, _TOKEN_INTEGRITY_LEVEL, _TOKEN_IS_APP_CONTAINER = 20, 25, 29
_SE_GROUP_INTEGRITY: Final = 0x20
_TICKS_PER_SECOND: Final = 10_000_000
_CHUNK: Final = 64 * 1024
_KILLED: Final = 1
# How the kernel ends a child that hit a limit: ERROR_NOT_ENOUGH_QUOTA (job time), STATUS_NO_MEMORY,
# STATUS_COMMITMENT_LIMIT and STATUS_QUOTA_EXCEEDED.
CPU_EXHAUSTED_EXIT: Final = 1816
RESOURCE_EXIT_CODES: Final = frozenset({CPU_EXHAUSTED_EXIT, 0xC0000017, 0xC000012D, 0xC0000044})


class ContainmentError(RuntimeError):
    """A containment step the kernel refused (``reason`` is a closed code; nothing ran)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ContainedFailure(StrEnum):
    START_FAILED = "START_FAILED"
    ISOLATION_UNAVAILABLE = "ISOLATION_UNAVAILABLE"
    TIMEOUT = "TIMEOUT"
    STDOUT_LIMIT = "STDOUT_LIMIT"
    STDERR_LIMIT = "STDERR_LIMIT"
    RESOURCE_LIMIT = "RESOURCE_LIMIT"
    DISK_FULL = "DISK_FULL"  # perhaps through another program


@dataclass(frozen=True)
class JobLimits:
    memory_bytes: int
    cpu_seconds: int
    processes: int = SINGLE_PROCESS

    def __post_init__(self) -> None:
        if self.memory_bytes < 1 or self.cpu_seconds < 1 or self.processes < 1:
            raise ValueError("JOB_LIMITS_INVALID")


@dataclass(frozen=True)
class ContainedRun:
    """``failure`` is ``None`` when the child exited by itself inside every bound."""

    failure: ContainedFailure | None
    returncode: int | None
    stdout: bytes
    stderr_bytes: int


class _BasicLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32)]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [("Basic", _BasicLimit), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class _AccountingAndIo(ctypes.Structure):
    """JOBOBJECT_BASIC_AND_IO_ACCOUNTING_INFORMATION."""

    _fields_ = [("Times", ctypes.c_int64 * 4), ("Counts", ctypes.c_uint32 * 4), ("Operations", ctypes.c_uint64 * 3),
                ("Read", ctypes.c_uint64), ("Written", ctypes.c_uint64), ("Other", ctypes.c_uint64)]


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32)]


class _IntegritySid(ctypes.Structure):
    """``S-1-16-<rid>``: revision 1, one sub-authority, SECURITY_MANDATORY_LABEL_AUTHORITY (16)."""

    _fields_ = [("Revision", ctypes.c_uint8), ("SubAuthorityCount", ctypes.c_uint8),
                ("Authority", ctypes.c_uint8 * 6), ("SubAuthority", ctypes.c_uint32)]


class ContainedChild(Protocol):
    """What the runner needs of a started, still suspended process (``subprocess.Popen`` has it)."""

    pid: int
    returncode: int | None
    stdin: IO[bytes] | None
    stdout: IO[bytes] | None
    stderr: IO[bytes] | None

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


@dataclass(frozen=True)
class Launch:
    """How to start a process, suspended and already in the given job, in a stronger boundary than this module's own, and
    the only folder that it may write to."""

    start: Callable[[Sequence[str], Mapping[str, str], int], ContainedChild | None]
    folder: Path | None = None


def _library(name: str) -> Any:
    loader = getattr(ctypes, "WinDLL", None)
    if loader is None:
        raise ContainmentError("PLATFORM_UNSUPPORTED")
    return loader(name, use_last_error=True)


def _kernel32() -> Any:
    lib = _library("kernel32")
    handle, dword, flag, pointer = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p
    signatures: dict[str, tuple[Any, list[Any]]] = {
        "CreateJobObjectW": (handle, [pointer, ctypes.c_wchar_p]),
        "SetInformationJobObject": (flag, [handle, flag, pointer, dword]),
        "QueryInformationJobObject": (flag, [handle, flag, pointer, dword, pointer]),
        "AssignProcessToJobObject": (flag, [handle, handle]),
        "TerminateJobObject": (flag, [handle, dword]),
        "OpenProcess": (handle, [dword, flag, dword]),
        "IsProcessInJob": (flag, [handle, handle, pointer]),
        "GetCurrentProcess": (handle, []),
        "CloseHandle": (flag, [handle]),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


def _advapi32() -> Any:
    lib = _library("advapi32")
    handle, dword, flag, pointer = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p
    lib.OpenProcessToken.restype, lib.OpenProcessToken.argtypes = flag, [handle, dword, ctypes.POINTER(handle)]
    lib.SetTokenInformation.restype, lib.SetTokenInformation.argtypes = flag, [handle, flag, pointer, dword]
    lib.GetTokenInformation.restype = flag
    lib.GetTokenInformation.argtypes = [handle, flag, pointer, dword, ctypes.POINTER(dword)]
    return lib


def _query_limits(kernel32: Any, job: int | None) -> _ExtendedLimit:
    """The limits of ``job``, or of the calling process's own job when ``None``."""
    info = _ExtendedLimit()
    if not kernel32.QueryInformationJobObject(job, _EXTENDED_LIMIT, ctypes.byref(info), ctypes.sizeof(info), None):
        raise ContainmentError("JOB_QUERY_FAILED")
    return info


def _holds(info: _ExtendedLimit, limits: JobLimits) -> bool:
    basic = info.Basic
    return bool(basic.LimitFlags & _REQUIRED_FLAGS == _REQUIRED_FLAGS
                and not basic.LimitFlags & (_BREAKAWAY_OK | _SILENT_BREAKAWAY_OK)
                and 0 < info.JobMemoryLimit <= limits.memory_bytes
                and 0 < basic.PerJobUserTimeLimit <= limits.cpu_seconds * _TICKS_PER_SECOND
                and 0 < basic.ActiveProcessLimit <= limits.processes)


class _Token:
    """The primary token of a process handle (closed by ``with``)."""

    def __init__(self, process: int, access: int) -> None:
        self._kernel32, self._advapi32 = _kernel32(), _advapi32()
        self._handle = ctypes.c_void_p()
        if not self._advapi32.OpenProcessToken(process, access, ctypes.byref(self._handle)):
            raise ContainmentError("TOKEN_OPEN_FAILED")

    def __enter__(self) -> _Token:
        return self

    def __exit__(self, *_: object) -> None:
        self._kernel32.CloseHandle(self._handle)

    def _read(self, kind: int) -> ctypes.Array[ctypes.c_char]:
        needed = ctypes.c_uint32(0)
        self._advapi32.GetTokenInformation(self._handle, kind, None, 0, ctypes.byref(needed))
        buffer = ctypes.create_string_buffer(max(int(needed.value), ctypes.sizeof(ctypes.c_uint32)))
        if not self._advapi32.GetTokenInformation(self._handle, kind, buffer, len(buffer), ctypes.byref(needed)):
            raise ContainmentError("TOKEN_QUERY_FAILED")
        return buffer

    def elevated(self) -> bool:
        return bool(ctypes.c_uint32.from_buffer(self._read(_TOKEN_ELEVATION)).value)

    def contained(self) -> bool:
        """Whether it is the token of an AppContainer."""
        return bool(ctypes.c_uint32.from_buffer(self._read(_TOKEN_IS_APP_CONTAINER)).value)

    def integrity(self) -> int:
        buffer = self._read(_TOKEN_INTEGRITY_LEVEL)
        label = _SidAndAttributes.from_buffer(buffer)
        return int(_IntegritySid.from_address(label.Sid).SubAuthority)

    def lower_integrity(self, rid: int) -> None:
        sid = _IntegritySid(1, 1, (ctypes.c_uint8 * 6)(0, 0, 0, 0, 0, 16), rid)
        label = _SidAndAttributes(ctypes.addressof(sid), _SE_GROUP_INTEGRITY)
        if not self._advapi32.SetTokenInformation(self._handle, _TOKEN_INTEGRITY_LEVEL, ctypes.byref(label),
                                                  ctypes.sizeof(label) + ctypes.sizeof(sid)):
            raise ContainmentError("INTEGRITY_REFUSED")
        if self.integrity() > rid:
            raise ContainmentError("INTEGRITY_NOT_APPLIED")


class ContainmentJob:
    """One Job Object for one child; the parent holds the only handle (kill-on-close)."""

    def __init__(self, limits: JobLimits) -> None:
        self._kernel32 = _kernel32()
        self._handle: int | None = self._kernel32.CreateJobObjectW(None, None)
        if not self._handle:
            raise ContainmentError("JOB_CREATE_FAILED")
        info = _ExtendedLimit()
        info.Basic.LimitFlags = _REQUIRED_FLAGS
        info.Basic.PerJobUserTimeLimit = limits.cpu_seconds * _TICKS_PER_SECOND
        info.Basic.ActiveProcessLimit = limits.processes
        info.JobMemoryLimit = limits.memory_bytes
        try:
            if not self._kernel32.SetInformationJobObject(self._handle, _EXTENDED_LIMIT, ctypes.byref(info),
                                                          ctypes.sizeof(info)):
                raise ContainmentError("JOB_LIMITS_REFUSED")
            screen = ctypes.c_uint32(_UI_ALL)
            if not self._kernel32.SetInformationJobObject(self._handle, _UI_LIMITS, ctypes.byref(screen), ctypes.sizeof(screen)):
                raise ContainmentError("JOB_LIMITS_REFUSED")
            if not _holds(_query_limits(self._kernel32, self._handle), limits):
                raise ContainmentError("JOB_LIMITS_NOT_APPLIED")
        except ContainmentError:
            self.close()
            raise

    @property
    def handle(self) -> int:
        if not self._handle:
            raise ContainmentError("JOB_CREATE_FAILED")
        return self._handle

    def contain(self, pid: int) -> None:
        """Put the suspended ``pid`` into the job, unless it was started in it, and lower its token to Low integrity."""
        process = self._kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE | _PROCESS_QUERY, 0, pid)
        if not process:
            raise ContainmentError("PROCESS_OPEN_FAILED")
        try:
            member = ctypes.c_int()
            if not self._kernel32.IsProcessInJob(process, self._handle, ctypes.byref(member)):
                raise ContainmentError("JOB_ASSIGN_FAILED")
            if not member.value and not self._kernel32.AssignProcessToJobObject(self._handle, process):
                raise ContainmentError("JOB_ASSIGN_FAILED")
            with _Token(process, _TOKEN_QUERY | _TOKEN_ADJUST_DEFAULT) as own:
                own.lower_integrity(LOW_INTEGRITY_RID)
        finally:
            self._kernel32.CloseHandle(process)

    def peak_memory(self) -> int:
        return int(_query_limits(self._kernel32, self._handle).PeakJobMemoryUsed)

    def written(self) -> int:
        """The bytes its processes wrote so far, pipes included."""
        info = _AccountingAndIo()
        if not self._kernel32.QueryInformationJobObject(self._handle, _ACCOUNTING_AND_IO, ctypes.byref(info), ctypes.sizeof(info), None):
            raise ContainmentError("JOB_QUERY_FAILED")
        return int(info.Written)

    def terminate(self) -> None:
        if self._handle:
            self._kernel32.TerminateJobObject(self._handle, _KILLED)

    def close(self) -> None:
        """Closing the only handle ends every process still in the job (idempotent)."""
        handle, self._handle = self._handle, None
        if handle:
            self._kernel32.CloseHandle(handle)


class EndsWithParent:
    """A Job Object whose only effect is that its processes end when this process closes it or dies."""

    def __init__(self) -> None:
        self._kernel32 = _kernel32()
        self._handle: int | None = self._kernel32.CreateJobObjectW(None, None)
        info = _ExtendedLimit()
        info.Basic.LimitFlags = _KILL_ON_JOB_CLOSE
        if not self._handle or not self._kernel32.SetInformationJobObject(
                self._handle, _EXTENDED_LIMIT, ctypes.byref(info), ctypes.sizeof(info)):
            self.close()
            raise ContainmentError("JOB_CREATE_FAILED")

    def adopt(self, pid: int) -> None:
        """Put a process this one just started (suspended) into the job, then let it run."""
        process = self._kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE | _PROCESS_QUERY, 0, pid)
        if not process:
            raise ContainmentError("PROCESS_OPEN_FAILED")
        try:
            if not self._kernel32.AssignProcessToJobObject(self._handle, process):
                raise ContainmentError("JOB_ASSIGN_FAILED")
        finally:
            self._kernel32.CloseHandle(process)
        _resume(pid)

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle:
            self._kernel32.CloseHandle(handle)


def elevated() -> bool:
    """Whether this process holds an elevated (administrator) token; raises ``ContainmentError`` if unknown."""
    with _Token(_kernel32().GetCurrentProcess(), _TOKEN_QUERY) as own:
        return own.elevated()


def self_contained(limits: JobLimits) -> bool:
    """A contained child's own check: its job enforces at least ``limits`` and its token is Low integrity."""
    try:
        kernel32 = _kernel32()
        with _Token(kernel32.GetCurrentProcess(), _TOKEN_QUERY) as own:
            return own.integrity() <= LOW_INTEGRITY_RID and _holds(_query_limits(kernel32, None), limits)
    except ContainmentError:
        return False


def interpreter_command(argv: Sequence[str], env: Mapping[str, str]) -> tuple[list[str], dict[str, str]]:
    """``argv`` (whose program is ``sys.executable``) as ONE process.

    A venv's ``python.exe`` is a launcher that starts the real interpreter as a second process, which the
    one-process job forbids. The base interpreter is started directly and told which environment it serves
    through ``__PYVENV_LAUNCHER__``, exactly as ``multiprocessing`` does."""
    base = getattr(sys, "_base_executable", None)
    if not base or os.path.normcase(base) == os.path.normcase(sys.executable):
        return list(argv), dict(env)
    return [base, *argv[1:]], {**env, "__PYVENV_LAUNCHER__": sys.executable}


def _system_environment(env: Mapping[str, str]) -> dict[str, str]:
    """``env`` plus ``SYSTEMROOT`` (needed to load system DLLs; not a credential)."""
    root = os.environ.get("SYSTEMROOT")
    return {**env, "SYSTEMROOT": root} if root and "SYSTEMROOT" not in env else dict(env)


def _spawn(argv: Sequence[str], env: Mapping[str, str]) -> ContainedChild | None:
    try:
        return subprocess.Popen(list(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                shell=False, env=_system_environment(env), close_fds=True,
                                cwd=os.path.dirname(argv[0]) or None,  # never a document folder: DLL search path
                                creationflags=CREATE_SUSPENDED | DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _resume(pid: int) -> None:
    import psutil  # type: ignore[import-untyped]  # parent only; declared runtime dependency without stubs

    try:
        psutil.Process(pid).resume()
    except (psutil.Error, OSError):
        raise ContainmentError("RESUME_FAILED") from None


class _Streams:
    """The three pipes, each served by one daemon thread under a hard cap.

    Windows pipes cannot be polled with ``selectors``. Every thread ends when the child does: the child is the
    only other holder of the pipe ends, and it is killed on every overrun."""

    def __init__(self, proc: ContainedChild, stdin: bytes, max_stdout: int, max_stderr: int) -> None:
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        self.stdout = bytearray()
        self.stderr_bytes = 0
        self.overrun: ContainedFailure | None = None
        self._changed = threading.Condition()
        self._draining = 2
        self._pairs = [(proc.stdin, self._thread(self._feed, proc.stdin, stdin)),
                       (proc.stdout, self._thread(self._drain, proc.stdout, max_stdout, True)),
                       (proc.stderr, self._thread(self._drain, proc.stderr, max_stderr, False))]
        for _, thread in self._pairs:
            thread.start()

    @staticmethod
    def _thread(target: Callable[..., None], *args: object) -> threading.Thread:
        return threading.Thread(target=target, args=args, daemon=True, name="pados-contained-io")

    @staticmethod
    def _feed(stream: IO[bytes], payload: bytes) -> None:
        view = memoryview(payload)
        try:
            for offset in range(0, len(view), _CHUNK):
                stream.write(view[offset:offset + _CHUNK])
            stream.flush()
        except (OSError, ValueError):
            pass  # the child closed its stdin (or was killed): its reply or exit code decides
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _drain(self, stream: IO[bytes], cap: int, keep: bool) -> None:
        total = 0
        overrun: ContainedFailure | None = None
        try:
            while chunk := os.read(stream.fileno(), min(_CHUNK, cap - total + 1)):
                total += len(chunk)
                if keep:
                    self.stdout.extend(chunk)
                else:
                    self.stderr_bytes = total
                if total > cap:
                    overrun = ContainedFailure.STDOUT_LIMIT if keep else ContainedFailure.STDERR_LIMIT
                    break
        except OSError:
            pass  # a broken pipe is the end of the stream
        with self._changed:
            self._draining -= 1
            self.overrun = self.overrun or overrun
            self._changed.notify_all()

    def wait(self, remaining: Callable[[], float], overrun: Callable[[], ContainedFailure | None]) -> ContainedFailure | None:
        """Until both outputs ended, one overran, the program wrote too much elsewhere, the disk is full, or the deadline passed."""
        while True:
            with self._changed:
                if not self._draining or self.overrun is not None:
                    return self.overrun
                left = remaining()
                if left <= 0:
                    return ContainedFailure.TIMEOUT
                self._changed.wait(min(left, CHECK_SECONDS))
            if failure := overrun():
                return failure

    def close(self) -> None:
        for stream, thread in self._pairs:
            thread.join(REAP_SECONDS)
            if not thread.is_alive():  # a thread still blocked on the pipe keeps its descriptor
                try:
                    stream.close()
                except OSError:
                    pass


def run_contained(argv: Sequence[str], *, stdin: bytes, env: Mapping[str, str], limits: JobLimits,
                  wall_seconds: float, max_stdout_bytes: int, max_stderr_bytes: int,
                  clock: Callable[[], float] = time.monotonic, launch: Launch | None = None) -> ContainedRun:
    """Run ``argv`` (absolute program, never a shell) contained; every bound yields a closed failure.

    ``launch`` starts the process in a stronger boundary than this module's own (``app_container.one_run``).

    The deadline starts before the job and the process are created, so startup counts against it."""
    deadline = clock() + wall_seconds
    try:
        if elevated():  # Low integrity does not take the administrator group away
            return ContainedRun(ContainedFailure.ISOLATION_UNAVAILABLE, None, b"", 0)
        job = ContainmentJob(limits)
    except ContainmentError:
        return ContainedRun(ContainedFailure.ISOLATION_UNAVAILABLE, None, b"", 0)
    try:
        proc = launch.start(argv, env, job.handle) if launch else _spawn(argv, env)
        if proc is None:
            return ContainedRun(ContainedFailure.START_FAILED, None, b"", 0)
        return _supervise(proc, job, stdin, lambda: deadline - clock(), max_stdout_bytes, max_stderr_bytes,
                          launch.folder if launch else None)
    except ContainmentError:  # from ``launch``: nothing ran
        return ContainedRun(ContainedFailure.ISOLATION_UNAVAILABLE, None, b"", 0)
    finally:
        job.close()


def _abandon(proc: ContainedChild, failure: ContainedFailure) -> ContainedRun:
    """End a child that never ran (still suspended) and release its pipes."""
    proc.kill()
    try:
        proc.wait(timeout=REAP_SECONDS)
    except subprocess.TimeoutExpired:
        pass
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()
    return ContainedRun(failure, None, b"", 0)


def _supervise(proc: ContainedChild, job: ContainmentJob, stdin: bytes, remaining: Callable[[], float],
               max_stdout: int, max_stderr: int, folder: Path | None) -> ContainedRun:
    try:
        job.contain(proc.pid)
        if remaining() <= 0:
            return _abandon(proc, ContainedFailure.TIMEOUT)
        _resume(proc.pid)
    except ContainmentError:
        return _abandon(proc, ContainedFailure.ISOLATION_UNAVAILABLE)
    except BaseException:  # an interrupt must not leave a suspended child behind
        _abandon(proc, ContainedFailure.ISOLATION_UNAVAILABLE)
        raise
    streams, free = _Streams(proc, stdin, max_stdout, max_stderr), free_space(folder)
    failure: ContainedFailure | None = None

    def overrun() -> ContainedFailure | None:
        if wrote_too_much(job.written() - len(streams.stdout) - streams.stderr_bytes, folder):
            return ContainedFailure.STDOUT_LIMIT
        return ContainedFailure.DISK_FULL if disk_full(folder, free) else None

    try:
        failure = streams.wait(remaining, overrun)
        if failure is None:
            try:
                proc.wait(timeout=max(0.0, remaining()))
            except subprocess.TimeoutExpired:
                failure = ContainedFailure.TIMEOUT
    finally:
        job.terminate()  # on overrun AND on success: nothing of the job survives
        try:
            proc.wait(timeout=REAP_SECONDS)
        except subprocess.TimeoutExpired:
            failure = failure or ContainedFailure.TIMEOUT
        streams.close()
    if failure is None and proc.returncode in RESOURCE_EXIT_CODES:
        failure = ContainedFailure.RESOURCE_LIMIT
    return ContainedRun(failure, proc.returncode, bytes(streams.stdout), streams.stderr_bytes)


__all__ = ["CPU_EXHAUSTED_EXIT", "LOW_INTEGRITY_RID", "ContainedFailure", "ContainedRun", "ContainmentError", "ContainmentJob",
           "JobLimits", "elevated", "interpreter_command", "run_contained", "self_contained"]
