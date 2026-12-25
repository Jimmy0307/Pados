# SPDX-License-Identifier: AGPL-3.0-only
"""A window station without a screen for contained programs, so that they never see the person's screen, windows or clipboard.

An AppContainer does not close these: every program of a sign-in shares the window station ``WinSta0``, and a program in a
container may draw the screen into a picture of its own. A desktop of its own inside ``WinSta0`` does not help, because
the program can open the person's desktop there. The second window station has no screen and no person, and a contained
program is refused ``WinSta0``.

The station is not PADOS's own. Without administrator rights Windows gives one more station to a sign-in, with a name that
Windows chooses, and every program that asks gets that one (browsers use it for their own sandboxes). Its access list is
the one of the program that asked first. So the list is read, and when it keeps containers out nothing is started. A
contained program can list the desktops of the other programs there, and open those whose access list lets containers in.
Its own desktop is made by this process. The limits of the Job Object keep a contained program from the windows and the
clipboard of the others. Windows removes the desktop when this process ends.
"""
from __future__ import annotations

import ctypes
import os
import threading
from typing import Any, Final

from pados.execution.windows_job import ContainmentError, _library

NO_DESKTOP: Final = "SANDBOX_DESKTOP_UNAVAILABLE"
_ALL_CONTAINERS: Final = "S-1-15-2-1"
_READ_LIST: Final = 0x20000
_ACCESS_LIST: Final = 4
_ONLY_INHERITED: Final = 0x08
_EVERYTHING: Final = 0x10000000
_STATION_RIGHTS: Final = 0x20022  # read its attributes and its access list, use its table of names
_DESKTOP_RIGHTS: Final = 0x20083  # read, create a window, write
_OWN_STATION, _OWN_DESKTOP = 0x37F, 0x1FF  # every right, for this process
_NAME: Final = 2
_LOCK = threading.Lock()
_made: list[tuple[str, Any, Any]] = []
_refused = threading.Event()


class _Security(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("descriptor", ctypes.c_void_p), ("inherit", ctypes.c_int)]


def _user32() -> Any:
    lib = _library("user32")
    pointer, dword, flag, text = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p
    signatures: dict[str, tuple[Any, list[Any]]] = {
        "CreateWindowStationW": (pointer, [text, dword, dword, pointer]),
        "CreateDesktopW": (pointer, [text, pointer, pointer, dword, dword, pointer]),
        "GetProcessWindowStation": (pointer, []),
        "SetProcessWindowStation": (flag, [pointer]),
        "OpenWindowStationW": (pointer, [text, flag, dword]),
        "GetUserObjectSecurity": (flag, [pointer, pointer, pointer, dword, pointer]),
        "CloseWindowStation": (flag, [pointer]),
        "GetUserObjectInformationW": (flag, [pointer, flag, pointer, dword, pointer]),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


class _Entry(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("size", ctypes.c_uint16), ("rights", ctypes.c_uint32)]


def _rights_of_containers(descriptor: Any) -> int:
    """What this security descriptor allows to every container: its entries in their order, a refusal before a permission wins."""
    lib = _library("advapi32")
    pointer, flag = ctypes.c_void_p, ctypes.c_int
    lib.GetSecurityDescriptorDacl.argtypes = [pointer, pointer, pointer, pointer]
    lib.GetAce.argtypes = [pointer, ctypes.c_uint32, pointer]
    lib.ConvertStringSidToSidW.argtypes, lib.EqualSid.argtypes = [ctypes.c_wchar_p, pointer], [pointer, pointer]
    present, defaulted, entries, everyone = flag(), flag(), pointer(), pointer()
    if not (lib.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(entries), ctypes.byref(defaulted))
            and lib.ConvertStringSidToSidW(_ALL_CONTAINERS, ctypes.byref(everyone))):
        raise ContainmentError(NO_DESKTOP)
    try:
        if not present.value or not entries.value:  # no list: open to everybody
            return _EVERYTHING
        allowed = denied = index = 0
        found = pointer()
        while lib.GetAce(entries, index, ctypes.byref(found)):
            entry, index = _Entry.from_address(found.value or 0), index + 1
            if entry.flags & _ONLY_INHERITED or entry.kind > 1 or not lib.EqualSid((found.value or 0) + ctypes.sizeof(_Entry), everyone):
                continue
            if entry.kind == 0:
                allowed |= entry.rights & ~denied
            else:
                denied |= entry.rights & ~allowed
        return allowed
    finally:
        _library("kernel32").LocalFree(everyone)


def _require_open_to_containers(user32: Any, name: str) -> None:
    station = user32.OpenWindowStationW(name, 0, _READ_LIST)
    if not station:
        raise ContainmentError(NO_DESKTOP)
    try:
        size, wanted = ctypes.c_uint32(), ctypes.c_uint32(_ACCESS_LIST)
        user32.GetUserObjectSecurity(station, ctypes.byref(wanted), None, 0, ctypes.byref(size))
        descriptor = ctypes.create_string_buffer(max(size.value, 1))
        if not user32.GetUserObjectSecurity(station, ctypes.byref(wanted), descriptor, size.value, ctypes.byref(size)):
            raise ContainmentError(NO_DESKTOP)
        rights = _rights_of_containers(descriptor)
        if not rights & _EVERYTHING and rights & _STATION_RIGHTS != _STATION_RIGHTS:
            raise ContainmentError(NO_DESKTOP)
    finally:
        user32.CloseWindowStation(station)


def _security(rights: int) -> _Security:
    """This user and the system everything, a container ``rights``, nobody else anything. Kept as long as the process."""
    from pados.identity.windows_account import token_account

    convert = _library("advapi32").ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    rules = f"D:P(A;;GA;;;{token_account().sid})(A;;GA;;;SY)(A;;{rights:#x};;;{_ALL_CONTAINERS})S:(ML;;NW;;;LW)"
    if not convert(rules, 1, ctypes.byref(descriptor), None):
        raise ContainmentError(NO_DESKTOP)
    return _Security(ctypes.sizeof(_Security), descriptor, 0)


def _make() -> tuple[str, Any, Any]:
    user32 = _user32()
    station = user32.CreateWindowStationW(None, 0, _OWN_STATION, ctypes.byref(_security(_STATION_RIGHTS)))
    if not station:  # Windows chooses the name; choosing one needs an administrator
        raise ContainmentError(NO_DESKTOP)
    name, before = ctypes.create_unicode_buffer(256), user32.GetProcessWindowStation()
    try:
        if not user32.GetUserObjectInformationW(station, _NAME, name, ctypes.sizeof(name), None):
            raise ContainmentError(NO_DESKTOP)
        _require_open_to_containers(user32, name.value)
    except ContainmentError:
        user32.CloseWindowStation(station)
        raise
    desktop, own = None, f"pados-{os.getpid()}"
    # A desktop is always made in the window station of the process, so this process changes over for that one call.
    if user32.SetProcessWindowStation(station):
        try:
            desktop = user32.CreateDesktopW(own, None, None, 0, _OWN_DESKTOP, ctypes.byref(_security(_DESKTOP_RIGHTS)))
        finally:
            back = user32.SetProcessWindowStation(before)
        if not back:
            raise ContainmentError(NO_DESKTOP)
    if not desktop:
        user32.CloseWindowStation(station)
        raise ContainmentError(NO_DESKTOP)
    return f"{name.value}\\{own}", station, desktop


def private_desktop() -> str:
    """The name for ``STARTUPINFO.lpDesktop``. Made once in each process."""
    with _LOCK:
        if not _made:
            _refused.set()
            _made.append(_make())
            _refused.clear()
        return _made[0][0]


def desktop_refused() -> bool:
    """Whether contained programs do not start because of the station or the desktop. The next start tries again."""
    return _refused.is_set()
