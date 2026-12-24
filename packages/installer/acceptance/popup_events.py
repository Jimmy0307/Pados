# SPDX-License-Identifier: AGPL-3.0-only
"""The error windows that Windows wrote to the System log (event 26, Application Popup), and which of them belong to a test."""
from __future__ import annotations

import ctypes
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime

import psutil

WEVTUTIL = r"C:\Windows\System32\wevtutil.exe"
PROGRAMS = frozenset({"node.exe", "python.exe", "pythonw.exe", "postgres.exe", "pg_ctl.exe", "pg_dump.exe", "pg_restore.exe", "pg_isready.exe",
                      "initdb.exe", "pados.exe", "pados-run.exe", "uninstall.exe"})
_SPACE = "{http://schemas.microsoft.com/win/2004/08/events/event}"
_FOLDER = re.compile(r"(?:[a-z]:|\\\?\?|\\device)\\", re.IGNORECASE)
_BEFORE, _AFTER = 5.0, 1.0  # seconds between the start of a program and its error window
_WORKED = 0.05  # seconds of computing; a program that Windows cannot load has none
_ERROR_OF_WINDOWS, _RUNS = 0xC0000000, 259
_LIMITED_INFORMATION = 0x1000


@dataclass(frozen=True)
class Popup:
    at: float
    caption: str
    message: str

    @property
    def program(self) -> str:
        return self.caption.split(" - ")[0].strip().casefold()


@dataclass(frozen=True)
class Started:
    """A program of the test. The handle keeps its exit code after its end."""

    name: str
    at: float
    pid: int
    handle: int = field(default=0, compare=False)

    def __post_init__(self) -> None:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        object.__setattr__(self, "handle", kernel32.OpenProcess(_LIMITED_INFORMATION, False, self.pid) or 0)

    def never_worked(self) -> bool:
        code = wintypes.DWORD(_RUNS)
        if self.handle:
            ctypes.WinDLL("kernel32").GetExitCodeProcess(wintypes.HANDLE(self.handle), ctypes.byref(code))
        if code.value != _RUNS:
            return code.value >= _ERROR_OF_WINDOWS
        try:
            used = psutil.Process(self.pid).cpu_times()
        except psutil.Error:
            return False
        return bool(used.user + used.system < _WORKED)


def is_ours(popup: Popup, marker: str, started: Iterable[Started]) -> bool:
    text = f"{popup.caption} {popup.message}".casefold()
    if marker.casefold() in text:
        return True
    if _FOLDER.search(text) or popup.program not in PROGRAMS:
        return False
    return any(one.name == popup.program and popup.at - _BEFORE <= one.at <= popup.at + _AFTER and one.never_worked() for one in started)


def parse(text: str) -> list[Popup]:
    found = []
    for event in ET.fromstring(f"<all>{text}</all>"):  # noqa: S314 - the answer of a program of Windows
        stamp = event.find(f"{_SPACE}System/{_SPACE}TimeCreated")
        data = {item.get("Name"): item.text or "" for item in event.iter(f"{_SPACE}Data")}
        if stamp is not None:
            at = datetime.fromisoformat(stamp.get("SystemTime", "").replace("Z", "+00:00")).timestamp()
            found.append(Popup(at, data.get("Caption", ""), data.get("Message", "")))
    return found


def popups(since: float) -> list[Popup]:
    """Since that Unix time."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(since))
    query = f"*[System[Provider[@Name='Application Popup'] and (EventID=26) and TimeCreated[@SystemTime>='{stamp}']]]"
    done = subprocess.run([WEVTUTIL, "qe", "System", f"/q:{query}", "/f:xml", "/uni:true"], capture_output=True, timeout=60, check=True,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    return parse(re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f]", "", done.stdout.decode("utf-16", "replace")).lstrip("\ufeff"))
