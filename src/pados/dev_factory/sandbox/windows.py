# SPDX-License-Identifier: AGPL-3.0-only
"""An AppContainer in a Job Object.

A process in an AppContainer may open only what names the container (or all containers) in its access list. Nothing in a
user profile does, so the user's files, this program's records and other processes are out of reach. Without
capabilities it has no network, loopback included. Children inherit all of it and cannot leave the job.

Windows needs a registered profile to start a container process. It is created for the run and deleted afterwards; it
changes nothing outside the current user's own profile. Access is granted only on directories the factory created.
"""
from __future__ import annotations

import ctypes
import os
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pados.dev_factory.sandbox.base import Limits, SandboxResult, SandboxUnavailable, Toolchain, disk_low, tail
from pados.dev_factory.sandbox.workplace import temporary_folder
from pados.execution import app_container
from pados.execution.windows_job import _EXTENDED_LIMIT, _TICKS_PER_SECOND, ContainmentError, _ExtendedLimit
from pados.operability.stop_signal import stop_reason

_LIMIT_FLAGS = 0x4 | 0x8 | 0x200 | 0x400 | 0x2000  # job time, processes, job memory, no crash dialog, kill on close
_UI_LIMITS, _UI_ALL = 4, 0xFF
_ACCOUNTING = 1
_POLL_MS = 200
_WAIT_TIMEOUT = 0x102


class _Accounting(ctypes.Structure):
    _fields_ = [("times", ctypes.c_int64 * 4), ("faults", ctypes.c_uint32), ("total", ctypes.c_uint32),
                ("active", ctypes.c_uint32), ("terminated", ctypes.c_uint32)]


@contextmanager
def _refusals() -> Iterator[None]:
    """The shared container code speaks of containment; here every refusal means that the sandbox is unavailable."""
    try:
        yield
    except ContainmentError as exc:
        raise SandboxUnavailable(exc.reason) from None


def container_sid(name: str) -> str:
    with _refusals(), app_container.ContainerSid(name) as sid:
        return sid.text()


def register(name: str) -> None:
    """Register the container for the current user (idempotent)."""
    with _refusals():
        app_container.register(name, "PADOS development factory checks")


def unregister(name: str) -> None:
    """Delete the container's profile with its folder and registry hive, the only places a check can write to that are
    not deleted with its export."""
    with _refusals():
        app_container.unregister(name)


def admit(directory: Path, sid: str, *, write: bool = True, inherit: bool = True) -> None:
    """Give an empty directory the factory just created an access list of its own: this user, the system, the container."""
    with _refusals():
        app_container.admit(directory, sid, write=write, inherit=inherit)


def _program(name: str, tree: Path, toolchain: Toolchain) -> str:
    """The file to start. Windows would search this process's own directories, not those the check sees."""
    if "/" in name or "\\" in name:
        places = [tree]
    else:
        places = [Path(toolchain.python).parent, Path(app_container.system("System32")), Path(app_container.system())]
    found = next((place / (name + end) for place in places for end in ("", ".exe") if (place / (name + end)).is_file()), None)
    if found is None:
        raise SandboxUnavailable("CHECK_COMMAND_NOT_STARTED")
    return str(found)


class _Job:
    def __init__(self, limits: Limits) -> None:
        self.api = app_container.kernel()
        self.handle: int | None = self.api.CreateJobObjectW(None, None)
        info = _ExtendedLimit()
        info.Basic.LimitFlags = _LIMIT_FLAGS
        info.Basic.PerJobUserTimeLimit = limits.cpu_seconds * _TICKS_PER_SECOND
        info.Basic.ActiveProcessLimit = limits.processes
        info.JobMemoryLimit = limits.memory_bytes
        screen = ctypes.c_uint32(_UI_ALL)
        if not (self.handle
                and self.api.SetInformationJobObject(self.handle, _EXTENDED_LIMIT, ctypes.byref(info), ctypes.sizeof(info))
                and self.api.SetInformationJobObject(self.handle, _UI_LIMITS, ctypes.byref(screen), ctypes.sizeof(screen))):
            self.close()
            raise SandboxUnavailable("SANDBOX_JOB_UNAVAILABLE")

    def active(self) -> int:
        info = _Accounting()
        if not self.api.QueryInformationJobObject(self.handle, _ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None):
            raise SandboxUnavailable("SANDBOX_JOB_UNAVAILABLE")
        return int(info.active)

    def end(self) -> int:
        """End every process in the job, wait until none is left, and return how many were still running."""
        running = self.active()
        self.api.TerminateJobObject(self.handle, 1)
        deadline = time.monotonic() + 10
        while self.active():
            if time.monotonic() > deadline:
                raise SandboxUnavailable("SANDBOX_PROCESSES_SURVIVED")
            time.sleep(0.02)
        return running

    def close(self) -> None:
        handle, self.handle = self.handle, None
        if handle:
            self.api.CloseHandle(handle)


def _environment(tree: Path, toolchain: Toolchain, temporary: Path) -> dict[str, str]:
    """Fixed: nothing of the caller's environment is passed on except where Windows is installed."""
    root = app_container.system()
    return {"SYSTEMROOT": root, "WINDIR": root, "SYSTEMDRIVE": root[:2], "COMSPEC": app_container.system("System32", "cmd.exe"),
            "PATH": os.pathsep.join((os.path.dirname(toolchain.python), app_container.system("System32"), root)), "PATHEXT": ".COM;.EXE;.BAT;.CMD",
            "TEMP": str(temporary), "TMP": str(temporary), "HOME": str(temporary), "USERPROFILE": str(temporary),
            "APPDATA": str(temporary), "LOCALAPPDATA": str(temporary), "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1", "NUMBER_OF_PROCESSORS": str(os.cpu_count() or 1), "CI": "1"}


def run(name: str, argv: list[str], tree: Path, toolchain: Toolchain, scratch: Path, *, limits: Limits,
        timeout: float) -> SandboxResult:
    if sys.platform != "win32":
        raise SandboxUnavailable("SANDBOX_PLATFORM_UNSUPPORTED")
    import msvcrt

    argv = [_program(argv[0], tree, toolchain), *argv[1:]]
    unregister(name)  # whatever an earlier check left in the container's own folder and registry
    register(name)
    api, job = app_container.kernel(), _Job(limits)
    try:
        with _refusals(), app_container.ContainerSid(name) as sid, temporary_folder(scratch) as folder:
            temporary, log = folder / "tmp", folder / "output.log"
            temporary.mkdir()
            admit(temporary, sid.text())
            with log.open("wb") as out, open(os.devnull, "rb") as nothing:
                handles = [msvcrt.get_osfhandle(stream.fileno()) for stream in (out, nothing)]
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                out_handle, no_input = handles
                made = app_container.start(api, sid, job.handle, argv, tree, _environment(tree, toolchain, temporary),
                                           app_container.StandardHandles(no_input, out_handle, out_handle))
                try:
                    return _finish(api, job, made, log, timeout)
                finally:
                    try:
                        job.end()  # also after an exception: nothing may run while its folder is removed
                    finally:
                        api.CloseHandle(made.thread)
                        api.CloseHandle(made.process)
    finally:
        job.close()


def _finish(api: Any, job: _Job, made: app_container.StartedProcess, log: Path, timeout: float) -> SandboxResult:
    deadline, stopped = time.monotonic() + timeout, None
    while api.WaitForSingleObject(made.process, _POLL_MS) == _WAIT_TIMEOUT:
        if time.monotonic() > deadline or disk_low(log.parent) or stop_reason() is not None:
            stopped = "TIMEOUT" if time.monotonic() > deadline else "STOPPED" if stop_reason() is not None else "DISK_LOW"
            break
    code = ctypes.c_uint32()
    api.GetExitCodeProcess(made.process, ctypes.byref(code))
    ended = job.end()
    return SandboxResult(None if stopped else int(code.value), tail(log), stopped, ended)
