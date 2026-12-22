# SPDX-License-Identifier: AGPL-3.0-only
"""The Windows account and console an operator decision is issued from (R19-3, CR13d-01).

The account is the user of this process's access token: its SID, and the login and domain the system resolves
for that SID. ``USERNAME``, ``USERDOMAIN`` and ``getpass`` are environment-derived and never consulted. A stream
counts as interactive only if it is a real console (``GetConsoleMode``): ``isatty`` is also true for ``NUL``.

Used by the capability and training operator modules; importing it is harmless everywhere, and every failure is an
exception the caller turns into a closed refusal.
"""
from __future__ import annotations

import ctypes
import sys
from typing import IO, Any, NamedTuple

CONSOLE_INPUT, CONSOLE_OUTPUT = "CONIN$", "CONOUT$"
_NAME_CHARS = 257
_SID_TYPE_USER = 1


class TokenAccount(NamedTuple):
    sid: str
    login: str
    domain: str


def _library(name: str) -> Any:
    loader = getattr(ctypes, "WinDLL", None)
    if loader is None:
        raise OSError("PLATFORM_UNSUPPORTED")
    return loader(name, use_last_error=True)


def _token_sid() -> str:
    if sys.platform == "win32":
        from pados.identity.fs_security import current_user_sid

        return current_user_sid()
    raise OSError("PLATFORM_UNSUPPORTED")


def token_account() -> TokenAccount:
    """The user of this process's token, resolved by the operating system."""
    sid = _token_sid()
    advapi32, kernel32 = _library("advapi32"), _library("kernel32")
    advapi32.ConvertStringSidToSidW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.LookupAccountSidW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_void_p,
                                           ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    binary = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW(sid, ctypes.byref(binary)):
        raise OSError("SID_UNREADABLE")
    try:
        name, domain = ctypes.create_unicode_buffer(_NAME_CHARS), ctypes.create_unicode_buffer(_NAME_CHARS)
        name_size, domain_size = ctypes.c_uint32(_NAME_CHARS), ctypes.c_uint32(_NAME_CHARS)
        kind = ctypes.c_int(0)
        if not advapi32.LookupAccountSidW(None, binary, name, ctypes.byref(name_size), domain,
                                          ctypes.byref(domain_size), ctypes.byref(kind)):
            raise OSError("ACCOUNT_UNRESOLVED")
        if kind.value != _SID_TYPE_USER:
            raise OSError("ACCOUNT_NOT_A_USER")
        return TokenAccount(sid, name.value, domain.value)
    finally:
        kernel32.LocalFree(binary)


def is_console(stream: IO[Any] | None) -> bool:
    """Whether ``stream`` is attached to a console a person can use."""
    if sys.platform != "win32" or stream is None:
        return False
    import msvcrt

    kernel32 = _library("kernel32")
    kernel32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    try:
        handle = msvcrt.get_osfhandle(stream.fileno())
    except (OSError, ValueError, AttributeError):
        return False
    return bool(kernel32.GetConsoleMode(handle, ctypes.byref(ctypes.c_uint32(0))))


def read_console_line(prompt: str, limit: int) -> str:
    """Prompt on, and read one line from, the process's own console; a redirected stdin is never used."""
    with open(CONSOLE_OUTPUT, "w", encoding="utf-8") as output:
        output.write(prompt)
        output.flush()
    with open(CONSOLE_INPUT, encoding="utf-8") as terminal:
        return terminal.readline(limit)


def owner_only(descriptor: int) -> bool:
    """Whether the ACL of the open file grants access to this user, SYSTEM and administrators only."""
    if sys.platform == "win32":
        import msvcrt

        from pados.identity.fs_security import windows_handle_problem

        try:
            return windows_handle_problem(msvcrt.get_osfhandle(descriptor)) is None
        except OSError:
            return False
    return False
