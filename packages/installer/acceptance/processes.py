# SPDX-License-Identifier: AGPL-3.0-only
"""The running programs. Not ``psutil.process_iter(["exe"])``: it puts its answer on objects that all threads share, so the guard, which
looks all the time, took away what a test had just asked for."""
from __future__ import annotations

import contextlib
from collections.abc import Iterator

import psutil


def running() -> Iterator[tuple[psutil.Process, str, str]]:
    """(process, name, path); a program that ended meanwhile, or that this account may not ask, is left out."""
    for process in psutil.process_iter():
        with contextlib.suppress(psutil.Error, OSError):
            yield process, process.name(), process.exe() or ""


def names_below(*folders: str) -> list[str]:
    places = tuple(folder.casefold() for folder in folders)
    return sorted(name for _, name, path in running() if path.casefold().startswith(places))
