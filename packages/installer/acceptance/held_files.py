# SPDX-License-Identifier: AGPL-3.0-only
"""The test changes program files itself. Windows refuses that while another program has the file open: its telemetry service (DiagTrack)
reads a new node.exe for a moment. What matters is whether the holder can be PADOS:

* a named program that is not of PADOS: the test waits, 30 seconds at most;
* a program of the installation: failure;
* a program that is just ending does not say everything about itself any more. What it said before counts, when the number and the start time
  are the same. The number alone does not: Windows gives it to a new program;
* nobody that can be named, for the question takes Windows about 0.15 seconds: failure when a program of the installation ran at the refusal
  or was seen in the second before it. A program that the test started and whose end it has awaited holds nothing any more and does not
  count; what that program had started does. When there is none, it cannot be PADOS, and the test goes on;
* more than 3 refusals in one step, or more than 30 seconds for one change: failure in any case.

A program can also keep the file in its memory (a mapping) without having it open any more. Windows then refuses to write over it with
ERROR_USER_MAPPED_FILE, which Python calls "Invalid argument". The same rule judges that: Windows names such a program, too. Any other
"Invalid argument" is an error of the test.

After a refusal it asks who has the file open until nobody has, and only then it changes the file. Else a holder who was named a moment ago
could let go between a new refusal and the question, and nobody could explain that refusal. That nobody has it open is no reason to accept
anything: the change must succeed, and when it is refused again, that is a new refusal with the same rule. So a named holder
of others explains the whole wait, until nobody has the file open. Not being able to ask is not "nobody".

A limit of the test: a program of PADOS that takes the file for only 0.1 seconds while another program has it was seen in 52 of 60 tries (23 of
30 on a quiet computer, 29 of 30 beside other tests); for one second, in 30 of 30. A shorter hold is seen less often. When it is not seen, the
change is made and the run counts as WAITED.

Every refusal is in the evidence, with times and names. ``own_programs`` are the programs of the installation that ran at each refusal and at
the end. Nothing judges this list, and a program that starts and ends in between is not in it."""
from __future__ import annotations

import ctypes
import errno
import os
import time
from collections.abc import Callable, Sequence
from ctypes import wintypes
from pathlib import Path, PureWindowsPath
from typing import Any, TypeVar, cast

import psutil
from popup_events import PROGRAMS
from processes import right_now, running

Answer = TypeVar("Answer")
SECONDS, MOST, _BEFORE, _RECENT = 30.0, 3, 1.0, 10.0  # _RECENT: which ends are written down
_ATTRIBUTES, _SHARE_ALL, _EXISTING, _USERS_OF_THE_FILE = 0x80, 7, 3, 47  # FileProcessIdsUsingFileInformation
_NOT_THERE = (2, 3)  # ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND
_IS_MAPPED = 1224  # ERROR_USER_MAPPED_FILE
_OURS = ("pados", "uninstall", "un_", "conhost.exe", "postgres.exe")  # conhost.exe: the console of one of our programs


class FileHeld(ValueError):
    pass


class _Users(ctypes.Structure):
    _fields_ = (("count", wintypes.ULONG), ("ids", ctypes.c_size_t * 256))


def holders(path: Path) -> list[dict[str, Any]] | None:
    """The programs that have this file open, as Windows itself knows them. None: it did not answer. A file that is not there has nobody."""
    kernel32, ntdll = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("ntdll")
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ntdll.NtQueryInformationFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.LPVOID, wintypes.ULONG, wintypes.ULONG]
    file = kernel32.CreateFileW(str(path), _ATTRIBUTES, _SHARE_ALL, None, _EXISTING, 0, None)
    if file == wintypes.HANDLE(-1).value:
        return [] if ctypes.get_last_error() in _NOT_THERE else None
    users, status = _Users(), (ctypes.c_size_t * 2)()
    try:
        failed = ntdll.NtQueryInformationFile(file, status, ctypes.byref(users), ctypes.sizeof(users), _USERS_OF_THE_FILE)
    finally:
        kernel32.CloseHandle(file)
    return None if failed else [about(int(number)) for number in users.ids[: users.count]]


def about(number: int) -> dict[str, Any]:
    known: dict[str, Any] = {"pid": number}
    try:
        process = psutil.Process(number)
        known |= {"name": process.name(), "parent": process.ppid(), "began": process.create_time()}
        known["path"] = process.exe()
    except (psutil.Error, OSError):
        pass  # what is known until here
    if str(known.get("name", "")).casefold() == "svchost.exe":
        known["services"] = _services(number)
    return known


def shown(holder: dict[str, Any], marker: str) -> dict[str, Any]:
    """For the evidence, which others read: the path within Windows or within the installation, else only the name of the file."""
    holder = {**holder, "began": round(holder["began"], 1)} if "began" in holder else holder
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


def _with_what_was_known(holder: dict[str, Any], known: list[dict[str, Any]]) -> dict[str, Any]:
    """The same program has the same number and the same start time. ``known`` keeps one entry for each."""
    if "began" not in holder:
        known += [holder] if holder not in known else []
        return holder
    for number, before in enumerate(known):
        if (before["pid"], before.get("began")) == (holder["pid"], holder["began"]):
            known[number] = {**before, **{name: value for name, value in holder.items() if value}}
            return known[number]
    known.append(holder)
    return holder


def _own_right_now(run: Any) -> list[str]:
    """Who ended while it was asked counts as ours when it has the name of a program of PADOS and nobody awaited its end; not when its
    parent is such a program of another installation, for several runs can be at work."""
    programs, marker = right_now(), run.app_id.casefold()
    elsewhere = {pid for pid, _, name, path in programs if path and name.casefold() in PROGRAMS and marker not in path.casefold() and pid != os.getpid()}
    return [f"{name} ({pid})" for pid, parent, name, path in programs
            if (path and marker in path.casefold())
            or (path is None and name.casefold() in PROGRAMS and pid not in run.guard.awaited and parent not in elsewhere)]


def _judge(run: Any, path: Path, note: dict[str, Any], known: list[dict[str, Any]], alive: list[str]) -> tuple[bool, str]:
    """(whether nobody has it open, why it is a failure or ""). ``alive``: programs of the installation that ran at the refusal."""
    now, awaited = time.monotonic(), dict(run.guard.awaited)
    answer = holders(path)
    found = [_with_what_was_known(holder, known) for holder in answer or []]
    note["holders"] = [shown(holder, run.app_id) for holder in known]
    if any(is_ours(holder, run.app_id) for holder in found):
        return False, "a program of the installation has it open"
    if found and all(_has_name(holder) for holder in found):
        return False, ""
    if answer == [] and note["asked"]:
        return True, ""  # who had it was judged before, and now the change itself decides
    if alive := alive or _own_right_now(run) or run.guard.own_seen_within(_BEFORE):
        return False, f"holder not named, and programs of the installation were running: {alive}"
    note["not_named"] = "holder not named, no program of the installation was running"
    note["awaited_before"] = [f"{name} ({pid}) ended {now - at:.3f} s before" for pid, (name, at) in awaited.items() if now - at < _RECENT]
    return answer == [], ""


def _wait_for_nobody(run: Any, path: Path, note: dict[str, Any], known: list[dict[str, Any]], ends: float) -> str:
    """After one refusal, until nobody has the file open. The answer says why it is a failure, or ""."""
    note |= {"refusals": note["refusals"] + 1, "asked": 0}
    if sum(other["refusals"] for other in run.held if other["step"] == run.now) > MOST:
        return f"more than {MOST} refusals in one step"
    now = _own_right_now(run)  # before the first question: it is the faster one
    note["own_programs"]["at_each_refusal"].append(now)
    alive = now or run.guard.own_seen_within(_BEFORE)
    while True:  # without a pause: a program that has the file for a tenth of a second must be seen
        nobody, problem = _judge(run, path, note, known, alive)
        note["asked"] += 1
        if problem or nobody:
            return problem
        if time.monotonic() > ends:
            return "refused for too long"


def _windows_error(new: int | None = None) -> int:
    """What Windows answered to the last call of the C library in this thread. Python writes files through that library and keeps only its
    ``errno``. Asking Windows again would need a call that empties the file when it is not refused."""
    library, number = ctypes.CDLL("ucrtbase"), wintypes.ULONG()
    if new is not None:
        library._set_doserrno(wintypes.ULONG(new))
    library._get_doserrno(ctypes.byref(number))
    return number.value


def _attempt(path: Path, action: Callable[[Path], Answer]) -> tuple[Answer | None, OSError | None, int]:
    """(answer, refusal, error of Windows). An error that is no refusal is raised."""
    _windows_error(0)  # the number of an earlier refusal must not count
    try:
        return action(path), None, 0
    except OSError as error:
        code = _windows_error()
        if isinstance(error, PermissionError) or (error.errno == errno.EINVAL and code == _IS_MAPPED):
            return None, error, code
        raise


def change(run: Any, path: Path, action: Callable[[Path], Answer], *, seconds: float = SECONDS) -> Answer:
    """``action(path)``, once more when a program that cannot be PADOS has let go of the file. ``run.held`` gets an entry when it was refused."""
    began, note, known = time.monotonic(), dict[str, Any](), list[dict[str, Any]]()
    while True:
        answer, refusal, code = _attempt(path, action)
        if refusal is None:
            break
        if not note:
            note |= {"step": run.now, "file": path.name, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "holders": [],
                     "refusals": 0, "result": "FAILED", "own_programs": {"at_each_refusal": [], "at_the_end": []}}
            run.held.append(note)
        note["windows_error"] = code
        problem = _wait_for_nobody(run, path, note, known, began + seconds)
        note["seconds"] = round(time.monotonic() - began, 2)
        if problem:
            note["own_programs"]["at_the_end"] = _own_right_now(run)
            note["why"] = problem
            raise FileHeld(f"{refusal}; {problem}; held by {note['holders'] or 'nobody that Windows names'}") from refusal
    if note:
        note |= {"seconds": round(time.monotonic() - began, 2), "result": "WAITED"}
        note["own_programs"]["at_the_end"] = _own_right_now(run)  # after the change: nothing comes between the last question and it
    return cast(Answer, answer)


def scene(marker: str, files: Sequence[Path]) -> dict[str, Any]:
    """For the evidence of a failure, before the installation is removed: our programs that still run, and who has which file open."""
    ours = [shown(about(process.pid), marker) for process, _, path in running() if marker.casefold() in path.casefold()]
    answers = {path.name: holders(path) for path in files}
    opened = {name: "Windows did not answer" if found is None else [shown(one, marker) for one in found] for name, found in answers.items() if found != []}
    return {"programs_of_the_installation": ours, "open_files": opened,
            "missing_files": [path.name for path in files if not path.exists()]}
