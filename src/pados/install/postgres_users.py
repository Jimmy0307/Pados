# SPDX-License-Identifier: AGPL-3.0-only
"""Which programs use the private PostgreSQL now, so that nobody stops it under another one.

One empty file per program, ``<process id>-<start time>``. A program that ended without saying so is recognized: its
number is free, or belongs to a process with another start time. Call these only inside the lock of ``postgres_cli``.
"""
from __future__ import annotations

import re
from pathlib import Path

import psutil  # type: ignore[import-untyped]  # declared runtime dependency; no stubs are pinned

from pados.runtime_plane.process_start import process_start

FOLDER = Path("state") / "postgres-users"
_NAME = re.compile(r"(\d+)-(\d+)")


def _mark(pid: int) -> str | None:
    try:
        return f"{pid}-{int(process_start(psutil.Process(pid)) * 1000)}"
    except psutil.Error:
        return None


def add(home: Path, pid: int) -> None:
    name = _mark(pid)
    if name:
        (home / FOLDER).mkdir(parents=True, exist_ok=True)
        (home / FOLDER / name).touch()


def remove(home: Path, pid: int) -> None:
    for path in (home / FOLDER).glob(f"{pid}-*"):
        path.unlink(missing_ok=True)


def living(home: Path) -> list[int]:
    found = []
    for path in list((home / FOLDER).glob("*-*")):
        match = _NAME.fullmatch(path.name)
        if match and _mark(int(match[1])) == path.name:
            found.append(int(match[1]))
        else:
            path.unlink(missing_ok=True)
    return sorted(found)
