# SPDX-License-Identifier: AGPL-3.0-only
"""A window station of its own for contained programs, so that they never see the person's screen, windows or clipboard.

An AppContainer does not close these: every program of a sign-in shares the window station ``WinSta0``, and a program in a
container may draw the screen into a picture of its own. A desktop of its own inside ``WinSta0`` does not help, because
the program can open the person's desktop there. A second window station has no screen, no person and an empty
clipboard, and a contained program is refused ``WinSta0``.

One station and one desktop serve every contained program of this process; the limits of its Job Object keep the
programs from each other's windows and from the clipboard they share. Windows removes both when this process ends.
"""
from __future__ import annotations

import ctypes
import os
import threading
from typing import Any, Final

from pados.execution.windows_job import ContainmentError, _library

NO_DESKTOP: Final = "SANDBOX_DESKTOP_UNAVAILABLE"
_ALL_CONTAINERS: Final = "S-1-15-2-1"
_STATION_RIGHTS: Final = 0x20022  # read its attributes and its access list, use its table of names
_DESKTOP_RIGHTS: Final = 0x20083  # read, create a window, write
_OWN_STATION, _OWN_DESKTOP = 0x37F, 0x1FF  # every right, for this process
_NAME: Final = 2
_LOCK = threading.Lock()
_made: list[tuple[str, Any, Any]] = []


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
        "CloseWindowStation": (flag, [pointer]),
        "GetUserObjectInformationW": (flag, [pointer, flag, pointer, dword, pointer]),
    }
    for name, (result, arguments) in signatures.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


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
    desktop, own = None, f"pados-{os.getpid()}"
    # A desktop is always made in the window station of the process, so this process changes over for that one call.
    if user32.GetUserObjectInformationW(station, _NAME, name, ctypes.sizeof(name), None) and user32.SetProcessWindowStation(station):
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
            _made.append(_make())
        return _made[0][0]
