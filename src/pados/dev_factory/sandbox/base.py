# SPDX-License-Identifier: AGPL-3.0-only
"""What both sandboxes share."""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from pados.dev_factory.plan import FactoryError

MAX_OUTPUT = 256 * 1024
MIN_FREE_BYTES = 2 * 1024**3  # a check that fills the disk is stopped before the disk is full


class SandboxUnavailable(FactoryError):
    """This machine cannot provide the boundary. Nothing ran."""


@dataclass(frozen=True)
class Limits:
    memory_bytes: int = 4 * 1024**3
    processes: int = 128
    cpu_seconds: int = 3600


@dataclass(frozen=True)
class Toolchain:
    """The interpreter the checks use, as seen inside, and the directories it needs (read-only).

    ``launcher`` is the installation's own interpreter, never one of the project: on Linux it installs the system-call filter."""

    python: str
    roots: tuple[Path, ...]
    launcher: str


@dataclass(frozen=True)
class SandboxResult:
    """``exit_code`` is None when the check was stopped; ``stopped`` then says why."""

    exit_code: int | None
    output: bytes
    stopped: str | None = None
    processes_ended: int = 0  # still alive when the check's main process was over, and ended with it


def disk_low(path: Path) -> bool:
    return shutil.disk_usage(path).free < MIN_FREE_BYTES


def tail(path: Path) -> bytes:
    with path.open("rb") as stream:
        stream.seek(max(path.stat().st_size - MAX_OUTPUT, 0))
        return stream.read(MAX_OUTPUT)
