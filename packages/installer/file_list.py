# SPDX-License-Identifier: AGPL-3.0-only
"""``pados-files.txt``: every file of the Windows program with size and SHA-256, and the parts of Windows that it needs.

The start program (launcher/check.c) and the setup compare the installed files with it before anything runs. It is written once,
after the gate in ``native_files.py``; its last line is the hash of the others. Python standard library only.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from components import sha256_file
from native_files import NATIVE, check_native_files

NAME = "pados-files.txt"
FIRST = "pados-files 1"
PROGRAM_FOLDERS = {"node": ("",), "package": ("runtime/python",), "postgres": ("bin",)}
WINDOWS_MAX_PATH = 259  # characters; one more is the end mark


class FileListError(ValueError):
    pass


def windows_parts(stage: Path) -> set[str]:
    """The gate for each part of the program by itself: a DLL of another part does not count."""
    return {name for folder, programs in PROGRAM_FOLDERS.items() for name in check_native_files(stage / folder, programs)}


def entries(stage: Path) -> dict[str, tuple[int, str]]:
    files = sorted((path.relative_to(stage).as_posix(), path) for path in stage.rglob("*") if path.is_file())
    return {name: (path.stat().st_size, sha256_file(path)) for name, path in files if name != NAME}


def write(stage: Path, windows: set[str]) -> dict[str, tuple[int, str]]:
    found = entries(stage)
    if any("\n" in name or not name.isascii() for name in found):
        raise SystemExit("FILE_NAME_NOT_USABLE")
    lines = [FIRST, *(f"system {name}" for name in sorted(windows)),
             *(f"{digest} {size} {'x' if name.lower().endswith(NATIVE) else '-'} {name}" for name, (size, digest) in found.items())]
    text = "".join(f"{line}\n" for line in lines)
    (stage / NAME).write_text(f"{text}end {hashlib.sha256(text.encode()).hexdigest()}\n", encoding="ascii", newline="\n")
    return found


def read(folder: Path) -> dict[str, tuple[int, str]]:
    text = (folder / NAME).read_text(encoding="ascii")
    body, _, end = text.rpartition("end ")
    if not body.startswith(f"{FIRST}\n") or end.strip() != hashlib.sha256(body.encode()).hexdigest():
        raise FileListError("FILE_LIST_DAMAGED")
    rows = [line.split(" ", 3) for line in body.splitlines()[1:] if not line.startswith("system ")]
    return {name: (int(size), digest) for digest, size, _, name in rows}


def differences(folder: Path, expected: dict[str, tuple[int, str]], *, ignore: frozenset[str] = frozenset()) -> list[str]:
    actual = entries(folder)
    return sorted(f"{'changed' if name in actual and name in expected else 'missing' if name in expected else 'extra'}: {name}"
                  for name in (actual.keys() | expected.keys()) - ignore if actual.get(name) != expected.get(name))


def longest_folder(stage: Path) -> int:
    """How long the path of the program folder may be, so that Windows can open every file in it."""
    return WINDOWS_MAX_PATH - 1 - max(len(name) for name in entries(stage))
