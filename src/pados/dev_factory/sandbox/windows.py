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
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pados.dev_factory.sandbox.base import Limits, SandboxResult, SandboxUnavailable, Toolchain, disk_low, tail
from pados.dev_factory.sandbox.workplace import temporary_folder
from pados.execution.windows_job import _EXTENDED_LIMIT, _TICKS_PER_SECOND, _ExtendedLimit, _kernel32, _library
from pados.operability.stop_signal import stop_reason

_LIMIT_FLAGS = 0x4 | 0x8 | 0x200 | 0x400 | 0x2000  # job time, processes, job memory, no crash dialog, kill on close
_UI_LIMITS, _UI_ALL = 4, 0xFF
_ACCOUNTING = 1
_ATTRIBUTE_HANDLES, _ATTRIBUTE_CONTAINER, _ATTRIBUTE_JOB = 0x20002, 0x20009, 0x2000D
_FLAGS = 0x00080000 | 0x00000400 | 0x08000000  # extended startup info, Unicode environment, no window
_POLL_MS = 200
_WAIT_TIMEOUT = 0x102
_ALREADY_EXISTS, _NOT_FOUND = 0x800700B7, 0x80070002


class _Startup(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32), ("reserved", ctypes.c_wchar_p), ("desktop", ctypes.c_wchar_p),
                ("title", ctypes.c_wchar_p), ("position", ctypes.c_uint32 * 7), ("flags", ctypes.c_uint32),
                ("show", ctypes.c_uint16), ("cb2", ctypes.c_uint16), ("reserved2", ctypes.c_void_p),
                ("stdin", ctypes.c_void_p), ("stdout", ctypes.c_void_p), ("stderr", ctypes.c_void_p),
                ("attributes", ctypes.c_void_p)]


_NO_ERROR_WINDOWS = 0x0001 | 0x0002 | 0x8000  # critical errors, faults, files that cannot be opened


class _Process(ctypes.Structure):
    _fields_ = [("process", ctypes.c_void_p), ("thread", ctypes.c_void_p), ("pid", ctypes.c_uint32), ("tid", ctypes.c_uint32)]


class _Capabilities(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("capabilities", ctypes.c_void_p), ("count", ctypes.c_uint32),
                ("reserved", ctypes.c_uint32)]


class _Accounting(ctypes.Structure):
    _fields_ = [("times", ctypes.c_int64 * 4), ("faults", ctypes.c_uint32), ("total", ctypes.c_uint32),
                ("active", ctypes.c_uint32), ("terminated", ctypes.c_uint32)]


def _api() -> Any:
    lib = _kernel32()
    pointer, dword, flag = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int
    signatures: dict[str, tuple[Any, list[Any]]] = {
        "InitializeProcThreadAttributeList": (flag, [pointer, dword, dword, pointer]),
        "UpdateProcThreadAttribute": (flag, [pointer, dword, ctypes.c_size_t, pointer, ctypes.c_size_t, pointer, pointer]),
        "DeleteProcThreadAttributeList": (None, [pointer]),
        "CreateProcessW": (flag, [ctypes.c_wchar_p, pointer, pointer, pointer, flag, dword, pointer, ctypes.c_wchar_p,
                                  pointer, pointer]),
        "WaitForSingleObject": (dword, [pointer, dword]),
        "GetExitCodeProcess": (flag, [pointer, pointer]),
        "LocalFree": (pointer, [pointer]),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


class _ContainerSid:
    """The container's SID in memory (freed on close)."""

    def __init__(self, name: str) -> None:
        self.pointer = ctypes.c_void_p()
        derive = _library("userenv").DeriveAppContainerSidFromAppContainerName
        derive.restype, derive.argtypes = ctypes.c_long, [ctypes.c_wchar_p, ctypes.c_void_p]
        if derive(name, ctypes.byref(self.pointer)) != 0:
            raise SandboxUnavailable("SANDBOX_CONTAINER_UNAVAILABLE")

    def __enter__(self) -> _ContainerSid:
        return self

    def __exit__(self, *_: object) -> None:
        free = _library("advapi32").FreeSid
        free.restype, free.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        free(self.pointer)

    def text(self) -> str:
        convert = _library("advapi32").ConvertSidToStringSidW
        convert.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        value = ctypes.c_wchar_p()
        if not convert(self.pointer, ctypes.byref(value)) or value.value is None:
            raise SandboxUnavailable("SANDBOX_CONTAINER_UNAVAILABLE")
        found = value.value
        _api().LocalFree(value)
        return found


def container_sid(name: str) -> str:
    with _ContainerSid(name) as sid:
        return sid.text()


def register(name: str) -> None:
    """Register the container for the current user (idempotent)."""
    create = _library("userenv").CreateAppContainerProfile
    create.restype = ctypes.c_long
    create.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
    sid = ctypes.c_void_p()
    result = create(name, name, "PADOS development factory checks", None, 0, ctypes.byref(sid)) & 0xFFFFFFFF
    if result not in (0, _ALREADY_EXISTS):
        raise SandboxUnavailable("SANDBOX_CONTAINER_UNAVAILABLE")


def unregister(name: str) -> None:
    """Delete the container's profile with its folder and registry hive, the only places a check can write to that are
    not deleted with its export."""
    delete = _library("userenv").DeleteAppContainerProfile
    delete.restype, delete.argtypes = ctypes.c_long, [ctypes.c_wchar_p]
    if delete(name) & 0xFFFFFFFF not in (0, _NOT_FOUND):
        raise SandboxUnavailable("SANDBOX_CONTAINER_NOT_CLEARED")


def _program(name: str, tree: Path, toolchain: Toolchain) -> str:
    """The file to start. Windows would search this process's own directories, not those the check sees."""
    if "/" in name or "\\" in name:
        places = [tree]
    else:
        places = [Path(toolchain.python).parent, Path(_system("System32")), Path(_system())]
    found = next((place / (name + end) for place in places for end in ("", ".exe") if (place / (name + end)).is_file()), None)
    if found is None:
        raise SandboxUnavailable("CHECK_COMMAND_NOT_STARTED")
    return str(found)


def _system(*parts: str) -> str:
    return os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), *parts)


def _icacls(path: Path, *arguments: str) -> None:
    done = subprocess.run([_system("System32", "icacls.exe"), str(path), *arguments, "/Q"], capture_output=True, check=False,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode != 0:
        raise SandboxUnavailable("SANDBOX_ACCESS_NOT_SET")


def admit(directory: Path, sid: str, *, write: bool = True, inherit: bool = True) -> None:
    """Give an empty directory the factory just created an access list of its own: this user, the system, the container.

    Nothing is inherited: a temporary directory, for example, may be open to other programs' sandbox accounts."""
    from pados.identity.windows_account import token_account

    _icacls(directory, "/inheritance:r", "/grant:r", f"*{token_account().sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
            f"*{sid}:{'(OI)(CI)' if inherit else ''}{'M' if write else 'RX'}")
    if write:  # a container runs at Low integrity, which may not write to unlabelled objects
        _icacls(directory, "/setintegritylevel", "(OI)(CI)L")


class _Job:
    def __init__(self, limits: Limits) -> None:
        self.api = _api()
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
    root = _system()
    return {"SYSTEMROOT": root, "WINDIR": root, "SYSTEMDRIVE": root[:2], "COMSPEC": _system("System32", "cmd.exe"),
            "PATH": os.pathsep.join((os.path.dirname(toolchain.python), _system("System32"), root)), "PATHEXT": ".COM;.EXE;.BAT;.CMD",
            "TEMP": str(temporary), "TMP": str(temporary), "HOME": str(temporary), "USERPROFILE": str(temporary),
            "APPDATA": str(temporary), "LOCALAPPDATA": str(temporary), "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1", "NUMBER_OF_PROCESSORS": str(os.cpu_count() or 1), "CI": "1"}


def _start(api: Any, sid: _ContainerSid, job: _Job, argv: Sequence[str], tree: Path, env: dict[str, str], out: int,
           nothing: int) -> _Process:
    """Create the process already inside the container and the job, with only its three standard handles."""
    capabilities = _Capabilities(sid.pointer, None, 0, 0)
    handles, jobs = (ctypes.c_void_p * 2)(nothing, out), (ctypes.c_void_p * 1)(job.handle)
    size = ctypes.c_size_t()
    api.InitializeProcThreadAttributeList(None, 3, 0, ctypes.byref(size))
    attributes = ctypes.create_string_buffer(size.value)
    if not api.InitializeProcThreadAttributeList(attributes, 3, 0, ctypes.byref(size)):
        raise SandboxUnavailable("SANDBOX_START_FAILED")
    try:
        for kind, value in ((_ATTRIBUTE_HANDLES, handles), (_ATTRIBUTE_CONTAINER, capabilities), (_ATTRIBUTE_JOB, jobs)):
            if not api.UpdateProcThreadAttribute(attributes, 0, kind, ctypes.byref(value), ctypes.sizeof(value), None, None):
                raise SandboxUnavailable("SANDBOX_START_FAILED")
        startup = _Startup(cb=ctypes.sizeof(_Startup), flags=0x100, stdin=nothing, stdout=out, stderr=out,
                           attributes=ctypes.addressof(attributes))
        block = ctypes.create_unicode_buffer("\0".join(f"{key}={env[key]}" for key in sorted(env, key=str.upper)) + "\0")
        line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        made = _Process()
        # The child inherits this: a program that Windows cannot load ends with an error and shows no window.
        api.SetErrorMode(api.GetErrorMode() | _NO_ERROR_WINDOWS)
        if not api.CreateProcessW(None, line, None, None, 1, _FLAGS, block, str(tree), ctypes.byref(startup), ctypes.byref(made)):
            raise SandboxUnavailable("CHECK_COMMAND_NOT_STARTED")
        return made
    finally:
        api.DeleteProcThreadAttributeList(attributes)


def run(name: str, argv: list[str], tree: Path, toolchain: Toolchain, scratch: Path, *, limits: Limits,
        timeout: float) -> SandboxResult:
    if sys.platform != "win32":
        raise SandboxUnavailable("SANDBOX_PLATFORM_UNSUPPORTED")
    import msvcrt

    argv = [_program(argv[0], tree, toolchain), *argv[1:]]
    unregister(name)  # whatever an earlier check left in the container's own folder and registry
    register(name)
    api, job = _api(), _Job(limits)
    try:
        with _ContainerSid(name) as sid, temporary_folder(scratch) as folder:
            temporary, log = folder / "tmp", folder / "output.log"
            temporary.mkdir()
            admit(temporary, sid.text())
            with log.open("wb") as out, open(os.devnull, "rb") as nothing:
                handles = [msvcrt.get_osfhandle(stream.fileno()) for stream in (out, nothing)]
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                made = _start(api, sid, job, argv, tree, _environment(tree, toolchain, temporary), *handles)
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


def _finish(api: Any, job: _Job, made: _Process, log: Path, timeout: float) -> SandboxResult:
    deadline, stopped = time.monotonic() + timeout, None
    while api.WaitForSingleObject(made.process, _POLL_MS) == _WAIT_TIMEOUT:
        if time.monotonic() > deadline or disk_low(log.parent) or stop_reason() is not None:
            stopped = "TIMEOUT" if time.monotonic() > deadline else "STOPPED" if stop_reason() is not None else "DISK_LOW"
            break
    code = ctypes.c_uint32()
    api.GetExitCodeProcess(made.process, ctypes.byref(code))
    ended = job.end()
    return SandboxResult(None if stopped else int(code.value), tail(log), stopped, ended)
