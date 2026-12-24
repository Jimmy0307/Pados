# SPDX-License-Identifier: AGPL-3.0-only
"""No error window, ever: a guard beside every test that starts the setup or PADOS.

Windows shows a window for a program that it cannot load (0xc000007b) and waits for a click, so that a silent setup hangs. It also
writes event 26 (Application Popup) to the System log. The guard looks at both, all the time. When it finds one that belongs to the
test it ends the processes of the test at once, and ``check`` raises with the file name. It never touches other processes.

Which events are ours, when several runs work at the same time (popup_events.py)? The text names the folder of the test: ours. It names
another folder: not ours. It names only a program (a missing DLL, 0xc0000142): ours when this test had just started a program of that
name, and that one never got to work: it ended with an error of Windows, or it still stands there without having computed anything.
"""
from __future__ import annotations

import ctypes
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path
from types import TracebackType

import psutil
from popup_events import PROGRAMS, Popup, Started, is_ours, popups

_DIALOG = "#32770"
_WINDOWS_EVERY, _LOG_EVERY, _PROGRAMS_EVERY = 0.2, 3.0, 0.4


class ErrorWindow(ValueError):
    pass


def _text(call: object, window: int) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    call(window, buffer, 512)  # type: ignore[operator]
    return buffer.value


def dialogs() -> list[tuple[int, int, str]]:
    """(window, process, title) of every visible dialog of this desktop."""
    user32, found = ctypes.WinDLL("user32"), []
    user32.GetWindowTextW.argtypes = user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(window: int, _: int) -> bool:
        if user32.IsWindowVisible(window) and _text(user32.GetClassNameW, window) == _DIALOG:
            process = wintypes.DWORD()
            user32.GetWindowThreadProcessId(window, ctypes.byref(process))
            found.append((window, process.value, _text(user32.GetWindowTextW, window)))
        return True

    user32.EnumWindows(each, 0)
    return found


class ErrorWindowGuard:
    """``marker``: a random part of the folder of the test; it is in the path of everything that the test installs."""

    def __init__(self, marker: str, *, dialogs_too: bool = True) -> None:
        self.marker, self.dialogs_too = marker.casefold(), dialogs_too
        self.started, self.found = time.time(), ""
        self._known = {window for window, _, _ in dialogs()}
        self.of_others: list[Popup] = []  # seen, and judged not to be ours; part of the evidence
        self._seen: dict[tuple[int, float], Started] = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="error-window-guard", daemon=True)

    def __enter__(self) -> ErrorWindowGuard:
        self._thread.start()
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self._stop.set()
        self._thread.join(timeout=60)
        self._look_at_log()
        if self.found and kind is None:
            self.check()

    def check(self) -> None:
        if self.found:
            raise ErrorWindow(self.found)

    def own(self) -> dict[int, psutil.Process]:
        """What this test started: the children of this process, and what runs from the folder of the test."""
        family = {child.pid: child for child in psutil.Process().children(recursive=True)}
        for process in psutil.process_iter(["exe"]):
            if self.marker in (process.info["exe"] or "").casefold():
                family[process.pid] = process
        return family

    def _watch(self) -> None:
        next_log = next_programs = 0.0
        while not self._stop.wait(_WINDOWS_EVERY) and not self.found:
            self._look_at_windows()
            if time.monotonic() >= next_programs:
                self._look_at_programs()
                next_programs = time.monotonic() + _PROGRAMS_EVERY
            if time.monotonic() >= next_log:
                self._look_at_log()
                next_log = time.monotonic() + _LOG_EVERY
            if self.found:
                self._end_own()

    def _look_at_windows(self) -> None:
        new = [item for item in dialogs() if item[0] not in self._known]
        if not new:
            return
        family = self.own()
        for window, process, title in new:
            if self.dialogs_too and process in family:
                self.found = f"A window appeared: {title!r} of {_name(process)}"
            elif process not in family:
                self._known.add(window)  # of another program; an error window of Windows itself is in the log

    def _look_at_log(self) -> None:
        found, seen = popups(self.started), tuple(self._seen.values())
        mine = [popup for popup in found if is_ours(popup, self.marker, seen)]
        self.of_others = [popup for popup in found if popup not in mine]
        if mine and not self.found:
            self.found = f"Windows showed an error window (event 26): {mine[0].caption}: {mine[0].message[-600:]}"

    def _look_at_programs(self) -> None:
        for process in self.own().values():
            try:
                key = (process.pid, process.create_time())
                if key not in self._seen and process.name().casefold() in PROGRAMS:
                    self._seen[key] = Started(process.name().casefold(), key[1], process.pid)
            except psutil.Error:
                continue

    def _end_own(self) -> None:
        for process in self.own().values():
            try:
                process.kill()
            except psutil.Error:
                continue


def _name(process: int) -> str:
    try:
        return Path(psutil.Process(process).exe()).name
    except psutil.Error:
        return f"process {process}"


def run_limited(command: str | list[str], seconds: float, *, cwd: Path, env: dict[str, str], output: Path) -> tuple[int, bytes, bytes]:
    """One command with a limit. At the limit everything that it started is ended, and the test fails. The output goes to files:
    a pipe would stay open as long as any grandchild lives."""
    out, err = output.with_suffix(".out"), output.with_suffix(".err")
    with out.open("wb") as first, err.open("wb") as second:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=first, stderr=second)
        try:
            code = process.wait(seconds)
        except subprocess.TimeoutExpired:
            family = [process, *psutil.Process(process.pid).children(recursive=True)]
            names = [item.name() for item in family[1:] if isinstance(item, psutil.Process) and item.is_running()]
            for item in family:
                item.kill()
            process.wait()
            raise ErrorWindow(f"No end after {seconds} s: {command!r:.300}; it had started {names}") from None
    return code, out.read_bytes(), err.read_bytes()
