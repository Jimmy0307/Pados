# SPDX-License-Identifier: AGPL-3.0-only
"""Windows AppContainers: what the development factory's checks and the contained document workers share.

A process in an AppContainer may open only what names the container (or all containers) in its access list. Nothing in a
user profile does, so the user's files, PADOS's records and other processes are out of reach. Without capabilities it
has no network, loopback included. Children inherit all of it.

Windows needs a registered profile to start a container process. It is made for one run and deleted afterwards, together
with the only folder and registry hive the process may write to; nothing outside the current user's profile changes.
Limits on memory, time and processes are not part of the container: every caller adds a Job Object.

Every step that Windows refuses is a ``ContainmentError`` with a closed code, and nothing has run.
"""
from __future__ import annotations

import ctypes
import math
import os
import subprocess
import sys
import threading
import weakref
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Final
from uuid import uuid4

from pados.execution import container_leftovers
from pados.execution.private_desktop import private_desktop
from pados.execution.windows_job import _TOKEN_QUERY, ContainedChild, ContainmentError, Launch, _kernel32, _library, _Token, interpreter_command

ALL_CONTAINERS: Final = "S-1-15-2-1"
CONTAINER_UNAVAILABLE: Final = "SANDBOX_CONTAINER_UNAVAILABLE"
START_FAILED: Final = "SANDBOX_START_FAILED"
NOT_STARTED: Final = "CHECK_COMMAND_NOT_STARTED"
_NO_ERROR_WINDOWS: Final = 0x0001 | 0x0002 | 0x8000  # critical errors, faults, files that cannot be opened
_ATTRIBUTE_HANDLES, _ATTRIBUTE_CONTAINER, _ATTRIBUTE_JOB = 0x20002, 0x20009, 0x2000D
_FLAGS: Final = 0x00080000 | 0x00000400 | 0x08000000  # extended startup info, Unicode environment, no window
_USE_STANDARD_HANDLES: Final = 0x100
_SUSPENDED: Final = 0x4 | 0x200  # and a process group of its own
_FOREVER: Final = 0xFFFFFFFF
_ALREADY_EXISTS, _NOT_FOUND = 0x800700B7, 0x80070002


class _Startup(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32), ("reserved", ctypes.c_wchar_p), ("desktop", ctypes.c_wchar_p),
                ("title", ctypes.c_wchar_p), ("position", ctypes.c_uint32 * 7), ("flags", ctypes.c_uint32),
                ("show", ctypes.c_uint16), ("cb2", ctypes.c_uint16), ("reserved2", ctypes.c_void_p),
                ("stdin", ctypes.c_void_p), ("stdout", ctypes.c_void_p), ("stderr", ctypes.c_void_p),
                ("attributes", ctypes.c_void_p)]


class StartedProcess(ctypes.Structure):
    """What Windows returns: the caller closes ``process`` and ``thread``."""

    _fields_ = [("process", ctypes.c_void_p), ("thread", ctypes.c_void_p), ("pid", ctypes.c_uint32), ("tid", ctypes.c_uint32)]


class _Capabilities(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("capabilities", ctypes.c_void_p), ("count", ctypes.c_uint32),
                ("reserved", ctypes.c_uint32)]


@dataclass(frozen=True)
class StandardHandles:
    """The only three handles of this process that the new one gets; each must be inheritable."""

    stdin: int
    stdout: int
    stderr: int


def kernel() -> Any:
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
        "TerminateProcess": (flag, [pointer, dword]),
        "LocalFree": (pointer, [pointer]),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


class ContainerSid:
    """The container's SID in memory (freed on close)."""

    def __init__(self, name: str) -> None:
        self.pointer = ctypes.c_void_p()
        derive = _library("userenv").DeriveAppContainerSidFromAppContainerName
        derive.restype, derive.argtypes = ctypes.c_long, [ctypes.c_wchar_p, ctypes.c_void_p]
        if derive(name, ctypes.byref(self.pointer)) != 0:
            raise ContainmentError(CONTAINER_UNAVAILABLE)

    def __enter__(self) -> ContainerSid:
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
            raise ContainmentError(CONTAINER_UNAVAILABLE)
        found = value.value
        kernel().LocalFree(value)
        return found


def register(name: str, description: str) -> bool:
    """Register the container for the current user. False: it was registered already."""
    create = _library("userenv").CreateAppContainerProfile
    create.restype = ctypes.c_long
    create.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
    sid = ctypes.c_void_p()
    result = create(name, name, description, None, 0, ctypes.byref(sid)) & 0xFFFFFFFF
    if result not in (0, _ALREADY_EXISTS):
        raise ContainmentError(CONTAINER_UNAVAILABLE)
    return bool(result == 0)


def unregister(name: str) -> None:
    """Delete the container's profile with its folder and registry hive."""
    delete = _library("userenv").DeleteAppContainerProfile
    delete.restype, delete.argtypes = ctypes.c_long, [ctypes.c_wchar_p]
    if delete(name) & 0xFFFFFFFF not in (0, _NOT_FOUND):
        raise ContainmentError("SANDBOX_CONTAINER_NOT_CLEARED")


def system(*parts: str) -> str:
    return os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), *parts)


def _icacls(path: Path, *arguments: str) -> None:
    done = subprocess.run([system("System32", "icacls.exe"), str(path), *arguments, "/Q"], capture_output=True, check=False,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode != 0:
        raise ContainmentError("SANDBOX_ACCESS_NOT_SET")


def admit(directory: Path, sid: str, *, write: bool = True, inherit: bool = True) -> None:
    """Give an empty directory PADOS just created an access list of its own: this user, the system, the container.

    Nothing is inherited: a temporary directory, for example, may be open to other programs' sandbox accounts."""
    from pados.identity.windows_account import token_account

    _icacls(directory, "/inheritance:r", "/grant:r", f"*{token_account().sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
            f"*{sid}:{'(OI)(CI)' if inherit else ''}{'M' if write else 'RX'}")
    if write:  # a container runs at Low integrity, which may not write to unlabelled objects
        _icacls(directory, "/setintegritylevel", "(OI)(CI)L")


class ContainedProcess:
    """A started process and this side's ends of its three pipes."""

    def __init__(self, api: Any, made: StartedProcess, ends: tuple[int, int, int]) -> None:
        self.pid = int(made.pid)
        self.returncode: int | None = None
        self.stdin: IO[bytes] | None = os.fdopen(ends[0], "wb", 0)
        self.stdout: IO[bytes] | None = os.fdopen(ends[1], "rb", 0)
        self.stderr: IO[bytes] | None = os.fdopen(ends[2], "rb", 0)
        self._api, self._process, self._ending = api, made.process, threading.Lock()
        self._close = weakref.finalize(self, api.CloseHandle, made.process)

    def kill(self) -> None:
        with self._ending:  # never with a handle that is closed and may name another process
            if self.returncode is None:
                self._api.TerminateProcess(self._process, 1)

    def wait(self, timeout: float | None = None) -> int:
        code = self.returncode
        if code is None:
            milliseconds = _FOREVER if timeout is None else max(0, math.ceil(timeout * 1000))
            if self._api.WaitForSingleObject(self._process, milliseconds) != 0:
                raise subprocess.TimeoutExpired("contained", timeout or 0.0)
            with self._ending:
                if self.returncode is None:
                    found = ctypes.c_uint32()
                    self._api.GetExitCodeProcess(self._process, ctypes.byref(found))
                    self.returncode = int(found.value)
                    self._close()
                code = self.returncode
        return code


def _launch(sid: ContainerSid, argv: Sequence[str], env: Mapping[str, str], job: int) -> ContainedChild | None:
    """In the job from its creation, suspended, with three pipes.

    Windows starts no container process without ``LOCALAPPDATA`` and replaces it, and the temporary folder, by folders of
    this container alone. Tesseract needs one: its library writes a JPEG to a file before it reads it. They are deleted
    with the container after the run."""
    if sys.platform != "win32":
        raise ContainmentError("PLATFORM_UNSUPPORTED")
    import msvcrt

    api, root = kernel(), system()
    theirs_in, ours_in = os.pipe()
    ours_out, theirs_out = os.pipe()
    ours_err, theirs_err = os.pipe()
    theirs, ours = (theirs_in, theirs_out, theirs_err), (ours_in, ours_out, ours_err)
    try:
        handles = [msvcrt.get_osfhandle(end) for end in theirs]
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        made = start(api, sid, job, argv, Path(argv[0]).parent, {**env, "SYSTEMROOT": root, "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", root)},
                     StandardHandles(*handles), flags=_SUSPENDED)
    except (ContainmentError, OSError):
        for end in ours:
            os.close(end)
        return None
    finally:
        for end in theirs:
            os.close(end)
    api.CloseHandle(made.thread)
    child = ContainedProcess(api, made, ours)
    try:
        with _Token(made.process, _TOKEN_QUERY) as identity:  # what the kernel says, not what was asked for
            if identity.contained():
                return child
        raise ContainmentError(CONTAINER_UNAVAILABLE)
    except ContainmentError:
        child.kill()
        raise


def _own_folder(sid: ContainerSid) -> Path:
    """The folder that Windows made for the container: the only place it may write to."""
    ask = _library("userenv").GetAppContainerFolderPath
    ask.restype, ask.argtypes = ctypes.c_long, [ctypes.c_wchar_p, ctypes.c_void_p]
    found = ctypes.c_wchar_p()
    if ask(sid.text(), ctypes.byref(found)) != 0 or found.value is None:
        raise ContainmentError(CONTAINER_UNAVAILABLE)
    folder = Path(found.value)
    free = _library("ole32").CoTaskMemFree
    free.restype, free.argtypes = None, [ctypes.c_void_p]
    free(found)
    return folder


@contextmanager
def one_run() -> Iterator[Launch]:
    """A container for one run, with a profile of its own, so that nothing stays from one document to the next."""
    name = f"pados.document.{uuid4().hex[:16]}"
    with container_leftovers.held(name):  # before it exists, so that no other process takes it for a leftover
        register(name, "PADOS document worker")
        try:
            with ContainerSid(name) as sid:
                yield Launch(lambda argv, env, job: _launch(sid, argv, env, job), _own_folder(sid))
        finally:
            try:
                unregister(name)
            except ContainmentError:  # it stays for ``container_leftovers``
                pass


_CLEARED = threading.Event()


def clear_leftovers() -> None:
    """Once in each process: remove what a killed one left."""
    if not _CLEARED.is_set():
        _CLEARED.set()
        container_leftovers.clear(unregister)


@contextmanager
def boundary(argv: Sequence[str], env: Mapping[str, str], *, interpreter: bool,
             confined: bool) -> Iterator[tuple[list[str], dict[str, str], Launch | None]]:
    """The command, its environment and how it is started: in a container of its own, or as this module's callers did
    before. ``interpreter``: the program is PADOS's own Python, of which a container needs the readable copy."""
    if not confined:
        yield *(interpreter_command(argv, env) if interpreter else (list(argv), dict(env))), None
        return
    from pados.execution.contained_program import python

    command = [str(python()), *argv[1:]] if interpreter else list(argv)
    clear_leftovers()
    with one_run() as launch:
        yield command, dict(env), launch


def start(api: Any, sid: ContainerSid, job: int | None, argv: Sequence[str], folder: Path, env: Mapping[str, str],
          handles: StandardHandles, *, flags: int = 0) -> StartedProcess:
    """Create the process already inside the container and the job, with only its three standard handles and on a
    desktop that is not the person's."""
    if not job:
        raise ContainmentError(START_FAILED)
    capabilities = _Capabilities(sid.pointer, None, 0, 0)
    passed = sorted({handles.stdin, handles.stdout, handles.stderr})
    inherited = (ctypes.c_void_p * len(passed))(*passed)
    wanted: list[tuple[int, Any]] = [(_ATTRIBUTE_HANDLES, inherited), (_ATTRIBUTE_CONTAINER, capabilities),
                                     (_ATTRIBUTE_JOB, (ctypes.c_void_p * 1)(job))]
    size = ctypes.c_size_t()
    api.InitializeProcThreadAttributeList(None, 3, 0, ctypes.byref(size))
    attributes = ctypes.create_string_buffer(size.value)
    if not api.InitializeProcThreadAttributeList(attributes, 3, 0, ctypes.byref(size)):
        raise ContainmentError(START_FAILED)
    try:
        for kind, value in wanted:
            if not api.UpdateProcThreadAttribute(attributes, 0, kind, ctypes.byref(value), ctypes.sizeof(value), None, None):
                raise ContainmentError(START_FAILED)
        startup = _Startup(cb=ctypes.sizeof(_Startup), flags=_USE_STANDARD_HANDLES, stdin=handles.stdin, stdout=handles.stdout,
                           stderr=handles.stderr, attributes=ctypes.addressof(attributes), desktop=private_desktop())
        block = ctypes.create_unicode_buffer("\0".join(f"{key}={env[key]}" for key in sorted(env, key=str.upper)) + "\0")
        line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        made = StartedProcess()
        # The child inherits this: a program that Windows cannot load ends with an error and shows no window.
        api.SetErrorMode(api.GetErrorMode() | _NO_ERROR_WINDOWS)
        if not api.CreateProcessW(None, line, None, None, 1, _FLAGS | flags, block, str(folder), ctypes.byref(startup),
                                  ctypes.byref(made)):
            raise ContainmentError(NOT_STARTED)
        return made
    finally:
        api.DeleteProcThreadAttributeList(attributes)
