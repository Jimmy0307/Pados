# SPDX-License-Identifier: AGPL-3.0-only
"""The test changes program files itself. Windows refuses that while another program has the file open: its telemetry service (DiagTrack)
reads a new node.exe for a moment. What matters is whether the holder can be PADOS:

* a named program that is not of PADOS: the test waits, 30 seconds at most;
* a program of the installation: failure;
* nobody that can be named, for the question takes Windows about 0.1 seconds: failure when a program of the installation ran at the refusal
  or was seen in the second before it. A program that the test started and whose end it has awaited holds nothing any more and does not
  count; what that program had started does. When there is none, it cannot be PADOS, and the test goes on;
* more than 3 refusals in one step, or one of more than 30 seconds: failure in any case.

Every refusal is in the evidence, with times and names."""
from __future__ import annotations

import ctypes
import os
import time
from collections.abc import Callable, Sequence
from ctypes import wintypes
from pathlib import Path, PureWindowsPath
from typing import Any, TypeVar

import psutil
from popup_events import PROGRAMS
from processes import right_now, running

Answer = TypeVar("Answer")
SECONDS, MOST, _PAUSE, _BEFORE, _RECENT = 30.0, 3, 0.05, 1.0, 10.0  # _RECENT: which ends are written down
_ATTRIBUTES, _SHARE_ALL, _EXISTING, _USERS_OF_THE_FILE = 0x80, 7, 3, 47  # FileProcessIdsUsingFileInformation
_OURS = ("pados", "uninstall", "un_", "conhost.exe", "postgres.exe")  # conhost.exe: the console of one of our programs


class FileHeld(ValueError):
    pass


class _Users(ctypes.Structure):
    _fields_ = (("count", wintypes.ULONG), ("ids", ctypes.c_size_t * 256))


def holders(path: Path) -> list[dict[str, Any]]:
    """The programs that have this file open, as Windows itself knows them."""
    kernel32, ntdll = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("ntdll")
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ntdll.NtQueryInformationFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.LPVOID, wintypes.ULONG, wintypes.ULONG]
    file = kernel32.CreateFileW(str(path), _ATTRIBUTES, _SHARE_ALL, None, _EXISTING, 0, None)
    if file == wintypes.HANDLE(-1).value:
        return []
    users, status = _Users(), (ctypes.c_size_t * 2)()
    try:
        failed = ntdll.NtQueryInformationFile(file, status, ctypes.byref(users), ctypes.sizeof(users), _USERS_OF_THE_FILE)
    finally:
        kernel32.CloseHandle(file)
    return [] if failed else [about(int(number)) for number in users.ids[: users.count]]


def about(number: int) -> dict[str, Any]:
    known: dict[str, Any] = {"pid": number}
    try:
        process = psutil.Process(number)
        known |= {"name": process.name(), "parent": process.ppid(), "began": round(process.create_time(), 1)}
        known["path"] = process.exe()
    except (psutil.Error, OSError):
        pass  # what is known until here
    if str(known.get("name", "")).casefold() == "svchost.exe":
        known["services"] = _services(number)
    return known


def shown(holder: dict[str, Any], marker: str) -> dict[str, Any]:
    """For the evidence, which others read: the path within Windows or within the installation, else only the name of the file."""
    if "path" not in holder:
        return holder
    path = PureWindowsPath(str(holder["path"]))
    inside = next((number for number, part in enumerate(path.parts) if part.casefold().startswith(marker.casefold())), len(path.parts) - 1)
    of_windows = path.is_relative_to(PureWindowsPath(os.environ.get("SystemRoot", r"C:\Windows")))
    return {**holder, "path": str(path if of_windows else PureWindowsPath(*path.parts[inside:]))}


def _services(number: int) -> list[str]:
    names = []
    for service in getattr(psutil, "win_service_iter", tuple)():
        try:
            if service.pid() == number:
                names.append(str(service.name()))
        except (psutil.Error, OSError):
            continue
    return names


def is_ours(holder: dict[str, Any], marker: str) -> bool:
    """A program of PADOS or its setup, or this test."""
    name, path = str(holder.get("name", "")).casefold(), str(holder.get("path", "")).casefold()
    return holder["pid"] == os.getpid() or marker.casefold() in path or name.startswith(_OURS)


def _has_name(holder: dict[str, Any]) -> bool:
    return bool(holder.get("name") and holder.get("path"))  # "System" has no path: it can stand for anybody


def _own_right_now(run: Any) -> list[str]:
    """Who ended while it was asked counts as ours when it has the name of a program of PADOS and nobody awaited its end; not when its
    parent is such a program of another installation, for several runs can be at work."""
    programs, marker = right_now(), run.app_id.casefold()
    elsewhere = {pid for pid, _, name, path in programs if path and name.casefold() in PROGRAMS and marker not in path.casefold() and pid != os.getpid()}
    return [f"{name} ({pid})" for pid, parent, name, path in programs
            if (path and marker in path.casefold())
            or (path is None and name.casefold() in PROGRAMS and pid not in run.guard.awaited and parent not in elsewhere)]


def _judge(run: Any, path: Path, note: dict[str, Any]) -> str:
    """"" = it may go on. The list of programs comes first: it is the faster question."""
    alive = _own_right_now(run) or run.guard.own_seen_within(_BEFORE)
    now, awaited = time.monotonic(), dict(run.guard.awaited)
    found = holders(path)
    note["holders"] += [one for holder in found if (one := shown(holder, run.app_id)) not in note["holders"]]
    if any(is_ours(holder, run.app_id) for holder in found):
        return "a program of the installation has it open"
    if found and all(_has_name(holder) for holder in found):
        return ""
    if alive:
        return f"holder not named, and programs of the installation were running: {alive}"
    note["not_named"] = "holder not named, no program of the installation was running"
    note["awaited_before"] = [f"{name} ({pid}) ended {now - at:.3f} s before" for pid, (name, at) in awaited.items() if now - at < _RECENT]
    return ""


def change(run: Any, path: Path, action: Callable[[Path], Answer], *, seconds: float = SECONDS) -> Answer:
    """``action(path)``, once more while a program that cannot be PADOS holds the file. ``run.held`` gets each refusal."""
    began, note = time.monotonic(), dict[str, Any]()
    while True:
        try:
            answer = action(path)
            break
        except PermissionError as error:
            if not note:
                note |= {"step": run.now, "file": path.name, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "holders": [], "result": "FAILED"}
                run.held.append(note)
            problem = _judge(run, path, note)
            note["seconds"] = round(time.monotonic() - began, 2)
            if not problem and note["seconds"] > seconds:
                problem = f"refused for more than {seconds:g} s"
            if not problem and sum(other["step"] == run.now for other in run.held) > MOST:
                problem = f"more than {MOST} refusals in one step"
            if problem:
                note["why"] = problem
                raise FileHeld(f"{error}; {problem}; held by {note['holders'] or 'nobody that Windows names'}") from error
            time.sleep(_PAUSE)
    if note:
        note |= {"seconds": round(time.monotonic() - began, 2), "result": "WAITED"}
    return answer


def scene(marker: str, files: Sequence[Path]) -> dict[str, Any]:
    """For the evidence of a failure, before the installation is removed: our programs that still run, and who has which file open."""
    ours = [shown(about(process.pid), marker) for process, _, path in running() if marker.casefold() in path.casefold()]
    return {"programs_of_the_installation": ours, "open_files": {path.name: [shown(one, marker) for one in found] for path in files if (found := holders(path))},
            "missing_files": [path.name for path in files if not path.exists()]}
