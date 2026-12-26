# SPDX-License-Identifier: AGPL-3.0-only
"""No error window, ever: a guard beside every test that starts the setup or PADOS.

Windows shows a window for a program that it cannot load (0xc000007b) and waits for a click, so that a silent setup hangs. It also
writes event 26 (Application Popup) to the System log. The guard looks at both, all the time. When it finds one that belongs to the
test it ends the processes of the test at once, and ``check`` raises with the file name. It never touches other processes.
A window of Windows itself outlives its program: it stands on the screen of whoever sits there until somebody closes it. So the guard
closes it, and only a window with exactly the title and the text of the event that belongs to the test.

Which events are ours, when several runs work at the same time (popup_events.py)? The text names the folder of the test: ours. It names
another folder: not ours. It names only a program (a missing DLL, 0xc0000142): ours when this test had just started a program of that
name, and that one never got to work: it ended with an error of Windows, or it still stands there without having computed anything.
"""
from __future__ import annotations

import ctypes
import subprocess
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from types import TracebackType

import psutil
from popup_events import PROGRAMS, Popup, Started, is_ours, popups
from processes import running

_DIALOG = "#32770"
_WINDOWS_EVERY, _LOG_EVERY, _PROGRAMS_EVERY = 0.2, 3.0, 0.4
_HURRY = 3.0  # seconds after a new window of another program: the log is read each time, for it can be one of Windows about us
_CLOSE, _CLOSE_SECONDS = 0x0010, 5.0  # WM_CLOSE
_COMMAND, _YES = 0x0111, 6  # WM_COMMAND, IDYES: what a click on Yes sends
_DRAWN = 1.0  # seconds; the event can be in the log before its window is on the screen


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


def _words_in(window: int) -> str:
    """The text in a message box of any program."""
    user32, found = ctypes.WinDLL("user32"), []
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(child: int, _: int) -> bool:
        buffer = ctypes.create_unicode_buffer(4096)
        user32.GetWindowTextW(child, buffer, 4096)
        found.append(buffer.value)
        return True

    user32.EnumChildWindows(window, each, 0)
    return " ".join(" ".join(found).split())


def windows_of(popup: Popup) -> list[int]:
    """The windows that stand there now with exactly the title and the text of this event."""
    message = " ".join(popup.message.split())
    return [window for window, _, title in dialogs() if message and title == popup.caption and message in _words_in(window)]


class ErrorWindowGuard:
    """``marker``: a random part of the folder of the test; it is in the path of everything that the test installs."""

    def __init__(self, marker: str, *, dialogs_too: bool = True) -> None:
        self.marker, self.dialogs_too = marker.casefold(), dialogs_too
        self.started, self.found = time.time(), ""
        self._known = {window for window, _, _ in dialogs()}
        self._before, self._hurry_until = frozenset(self._known), 0.0
        self._ours: list[Popup] = []
        self.stood: list[float] = []  # seconds that each window of Windows was on the screen
        self.of_others: list[Popup] = []  # seen, and judged not to be ours; part of the evidence
        self._seen: dict[tuple[int, float], Started] = {}
        self._own_last: dict[int, tuple[str, float]] = {}  # programs of the installation: name, and when each was seen last
        self.awaited: dict[int, tuple[str, float]] = {}  # programs that the test started and whose end it saw: name, and when
        self.question, self.answered = "", list[str]()  # words of a question of PADOS that the test expects, and the whole texts
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="error-window-guard", daemon=True)

    def __enter__(self) -> ErrorWindowGuard:
        self._thread.start()
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        self._stop.set()
        self._thread.join(timeout=60)
        self._look_at_log()
        if self.found:
            self._end_own()
            self._close_windows()
        if self.found and kind is None:
            self.check()

    def check(self) -> None:
        if self.found:
            raise ErrorWindow(self.found)

    def note_end(self, pid: int, name: str) -> None:
        self.awaited[pid] = (name, time.monotonic())

    def own_seen_within(self, seconds: float) -> list[str]:
        """Programs of the installation that were seen in this time, without those whose end the test itself has awaited: they hold
        nothing any more. What those had started counts, for nobody waited for it."""
        now = time.monotonic()
        return [f"{name} ({pid}), {now - at:.2f} s before" for pid, (name, at) in list(self._own_last.items())
                if now - at < seconds and not (pid in self.awaited and at <= self.awaited[pid][1])]

    def own(self) -> dict[int, psutil.Process]:
        """What this test started: the children of this process, and what runs from the folder of the test."""
        family = {child.pid: child for child in psutil.Process().children(recursive=True)}
        for process, name, path in running():
            if self.marker in path.casefold():
                family[process.pid] = process
                self._own_last[process.pid] = (name, time.monotonic())
        return family

    def _watch(self) -> None:
        next_log = next_programs = 0.0
        while not self._stop.wait(_WINDOWS_EVERY) and not self.found:
            self._look_at_windows()
            if time.monotonic() >= next_programs:
                self._look_at_programs()
                next_programs = time.monotonic() + _PROGRAMS_EVERY
            if time.monotonic() >= next_log or time.monotonic() < self._hurry_until:
                self._look_at_log()
                next_log = time.monotonic() + _LOG_EVERY
            if self.found:
                self._end_own()
                self._close_windows()

    def _look_at_windows(self) -> None:
        new = [item for item in dialogs() if item[0] not in self._known]
        if not new:
            return
        family = self.own()
        for window, process, title in new:
            if process in family and self.question and self.question in _words_in(window):
                self._say_yes(window)
            elif self.dialogs_too and process in family:
                self.found = f"A window appeared: {title!r} of {_name(process)}"
            elif process not in family:
                self._known.add(window)  # of another program; an error window of Windows itself is in the log
                self._hurry_until = time.monotonic() + _HURRY

    def _say_yes(self, window: int) -> None:
        """In the real window, as a person does. PADOS has no option that answers this question."""
        self._known.add(window)
        self.answered.append(_words_in(window))
        user32 = ctypes.WinDLL("user32")
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW(window, _COMMAND, _YES, 0)

    def _look_at_log(self) -> None:
        found, seen = popups(self.started), tuple(self._seen.values())
        mine = [popup for popup in found if is_ours(popup, self.marker, seen)]
        self.of_others = [popup for popup in found if popup not in mine]
        self._ours = mine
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

    def _close_windows(self) -> None:
        """Those of ``_ours`` that came after this guard began. What cannot be closed is named, for a person has to do it."""
        user32 = ctypes.WinDLL("user32")
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        for popup in self._ours:
            began = time.monotonic()
            until = began + _CLOSE_SECONDS
            first = still = set(windows_of(popup)) - self._before
            while not first and not self.stood and time.monotonic() < began + _DRAWN:
                time.sleep(0.05)
                first = still = set(windows_of(popup)) - self._before
            while still and time.monotonic() < until:
                for window in still:
                    user32.PostMessageW(window, _CLOSE, 0, 0)
                time.sleep(0.05)
                still = set(windows_of(popup)) - self._before
            if first and not still:
                self.stood.append(round(time.time() - popup.at, 1))
            if still and "stands there" not in self.found:
                self.found += " The window still stands there: close it by hand."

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


def run_limited(command: str | list[str], seconds: float, *, cwd: Path, env: dict[str, str], output: Path,
                ended: Callable[[int, str], None] | None = None) -> tuple[int, bytes, bytes]:
    """One command with a limit. At the limit everything that it started is ended, and the test fails. The output goes to files:
    a pipe would stay open as long as any grandchild lives. ``ended`` gets the process and its name when it has ended."""
    out, err = output.with_suffix(".out"), output.with_suffix(".err")
    with out.open("wb") as first, err.open("wb") as second:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=first, stderr=second)
        try:
            code = process.wait(seconds)
            if ended:
                ended(process.pid, Path(command.split('"')[1] if isinstance(command, str) else command[0]).name)
        except subprocess.TimeoutExpired:
            family = [process, *psutil.Process(process.pid).children(recursive=True)]
            names = [item.name() for item in family[1:] if isinstance(item, psutil.Process) and item.is_running()]
            for item in family:
                item.kill()
            process.wait()
            raise ErrorWindow(f"No end after {seconds} s: {command!r:.300}; it had started {names}") from None
    return code, out.read_bytes(), err.read_bytes()
