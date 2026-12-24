# SPDX-License-Identifier: AGPL-3.0-only
"""Windows container profiles that an interrupted run left behind.

Whoever makes a profile deletes it at the end: a sandbox of the development factory, a document worker. A process that was
killed can not, so the next one removes what is left: only profiles named by the pattern of PADOS and only when no process
holds the name. That of a document worker goes at once, because it may hold text of the document. The others stay a day,
because an older PADOS that runs beside this one does not hold them.
"""
from __future__ import annotations

import ctypes
import os
import re
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pados.execution.windows_job import ContainmentError

OWN = re.compile(r"pados\.(?:check\.[0-9a-f]{16}|factory\.[0-9]{8}-[0-9a-f]{8}|test\.[0-9a-f]{12}|document\.[0-9a-f]{16})")
DOCUMENT = "pados.document."  # every version of PADOS that makes these holds them
MIN_AGE = 24 * 3600.0
_MAPPINGS = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings"
_SYNCHRONIZE = 0x00100000


def _kernel() -> Any:
    found = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
    found.CreateMutexW.restype = found.OpenMutexW.restype = ctypes.c_void_p
    found.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    found.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    found.CloseHandle.argtypes = [ctypes.c_void_p]
    return found


@contextmanager
def held(name: str) -> Iterator[None]:
    """Marks the name as in use. Windows takes the mark back when the process ends, however it ends."""
    kernel = _kernel()
    handle = kernel.CreateMutexW(None, 0, f"Local\\{name}")
    try:
        yield
    finally:
        if handle:
            kernel.CloseHandle(handle)


_MARKS: dict[str, Any] = {}


def hold(name: str) -> None:
    """Marks the name as in use until this process ends."""
    if name not in _MARKS:
        _MARKS[name] = _kernel().CreateMutexW(None, 0, f"Local\\{name}")


def in_use(name: str) -> bool:
    kernel = _kernel()
    handle = kernel.OpenMutexW(_SYNCHRONIZE, 0, f"Local\\{name}")
    if handle:
        kernel.CloseHandle(handle)
    return bool(handle)


def registered() -> tuple[str, ...]:
    """The names of this account's container profiles that follow the pattern of PADOS."""
    if sys.platform != "win32":
        return ()
    import winreg

    found: list[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _MAPPINGS) as mappings:
            for index in range(winreg.QueryInfoKey(mappings)[0]):
                with winreg.OpenKey(mappings, winreg.EnumKey(mappings, index)) as entry:
                    found.append(str(winreg.QueryValueEx(entry, "Moniker")[0]))
    except OSError:  # another program changed the list just now; the next sandbox looks again
        pass
    return tuple(name for name in found if OWN.fullmatch(name))


def _age(name: str) -> float:
    """Seconds since the profile was made; 0 when that can not be told."""
    try:
        return time.time() - (Path(os.environ["LOCALAPPDATA"]) / "Packages" / name).stat().st_ctime
    except (KeyError, OSError):
        return 0.0


def clear(unregister: Callable[[str], None], *, min_age: float = MIN_AGE,
          refusal: type[Exception] = ContainmentError) -> tuple[str, ...]:
    """Removes what is left and names it. One that Windows does not give up stays for the next time."""
    gone: list[str] = []
    for name in registered():
        if (not name.startswith(DOCUMENT) and _age(name) < min_age) or in_use(name):
            continue
        try:
            unregister(name)
        except refusal:
            continue
        gone.append(name)
    return tuple(gone)
