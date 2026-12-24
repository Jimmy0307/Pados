# SPDX-License-Identifier: AGPL-3.0-only
"""The way out of a reservation book that nobody can read: ``pados model reset-work-list``.

The book says which model work runs, so an unreadable one refuses all of it. It cannot say any more who holds the GPU;
only processes of PADOS do, so the file is set aside when no other one runs. It is renamed, never deleted.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterable
from pathlib import Path, PureWindowsPath
from typing import Final

import psutil  # type: ignore[import-untyped]

from pados.config import Settings
from pados.connectivity.storage import store_lock
from pados.runtime_plane.capacity import exclusive_session_active, reservation_book
from pados.runtime_plane.reservations import EXCLUSIVE_ACTIVE, STORE_UNREADABLE, ReservationBook, ReservationRefused

READABLE: Final = "RESERVATION_STORE_READABLE"
STILL_RUNNING: Final = "PADOS_STILL_RUNNING"
NOT_MOVED: Final = "RESERVATION_STORE_NOT_MOVED"
COMMAND: Final = "pados model reset-work-list"
MEANINGS: Final = {
    STORE_UNREADABLE: (
        f"The list of running model work (reservations.json) is damaged. Stop PADOS (pados down), then run: {COMMAND}",
        f"執行中的模型工作清單（reservations.json）已損壞。請先停止 PADOS（pados down），再執行：{COMMAND}"),
    READABLE: ("The list of running model work can be read. Nothing was changed.", "執行中的模型工作清單可以讀取，沒有變更任何內容。"),
    STILL_RUNNING: (
        "PADOS or one of its commands still runs and may use a model. Stop it (pados down) or wait, then try again. Nothing was changed.",
        "PADOS 或其指令仍在執行，可能正在使用模型。請先停止（pados down）或等它結束後再試。沒有變更任何內容。"),
    EXCLUSIVE_ACTIVE: (
        "An exclusive session holds the machine. End it first, then try again. Nothing was changed.",
        "獨占工作階段正在使用這台電腦。請先結束它再試。沒有變更任何內容。"),
    NOT_MOVED: ("The file could not be renamed. Another program may hold it. Nothing was changed.",
                "無法重新命名檔案，可能有其他程式正在使用。沒有變更任何內容。"),
}


def is_pados(arguments: Iterable[str]) -> bool:
    """Whether a command line starts PADOS: its program, or one of its modules. A path that merely contains the name
    does not."""
    return any(item == "pados" or item.startswith("pados.") or PureWindowsPath(item).name.lower() in {"pados", "pados.exe"}
               for item in arguments)


def other_pados_processes() -> tuple[int, ...]:
    """Every process of PADOS this account can see, except this command and what started it."""
    me = psutil.Process()
    own = {me.pid, *(item.pid for item in me.parents())}
    return tuple(item.pid for item in psutil.process_iter(["cmdline"])
                 if item.pid not in own and is_pados(item.info["cmdline"] or ()))


def set_aside(book: ReservationBook, *, running: Callable[[], tuple[int, ...]] = other_pados_processes,
              session: Callable[[], bool] = exclusive_session_active) -> Path:
    """Rename the unreadable file and return its new place. The checks hold the book's lock, so nobody starts meanwhile."""
    with store_lock(book.path):
        try:
            book.read()
        except ReservationRefused:
            pass
        else:
            raise ReservationRefused(READABLE)
        if session():
            raise ReservationRefused(EXCLUSIVE_ACTIVE)
        if running():
            raise ReservationRefused(STILL_RUNNING)
        target = book.path.with_name(f"{book.path.name}.unreadable-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}")
        try:
            book.path.rename(target)
        except OSError:
            raise ReservationRefused(NOT_MOVED) from None
        return target


def reset(settings: Settings) -> Path:
    return set_aside(reservation_book(settings))
