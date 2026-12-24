# SPDX-License-Identifier: AGPL-3.0-only
"""The files of a project a language server may see: source files of its language, read once, and what was left out.

Nothing else is ever copied: no settings of the project (they can name programs and plugins), no ``.git``, no installed packages,
nothing behind a link, and no file with text shaped like a key.
"""
from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from pados.dev_factory.tree import is_link, safe_path, secret_shaped
from pados.packs.files.python_outline import SKIP_DIRS
from pados.packs.language_servers.protocol import lines_of
from pados.work_kinds.contract import ToolRefused

FILES_MAX, BYTES_MAX, FILE_MAX, LINES_MAX = 4000, 64 * 1024 * 1024, 1024 * 1024, 2_000_000


@dataclass(frozen=True)
class SourceFile:
    path: str
    data: bytes

    @cached_property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @cached_property
    def lines(self) -> list[str]:
        """The text the server gets, without a byte order mark."""
        return lines_of(self.data.decode("utf-8-sig"))


@dataclass(frozen=True)
class Project:
    files: Mapping[str, SourceFile]
    left_out: tuple[tuple[str, str], ...]  # path and closed code: a file or folder that could not be used
    skipped: tuple[str, ...]  # folders that are never looked at

    @cached_property
    def digest(self) -> str:
        """Names the exact state that was looked at: every path with the SHA-256 of its content."""
        listed = "".join(f"{path}\0{self.files[path].sha256}\n" for path in sorted(self.files))
        return hashlib.sha256(listed.encode("utf-8")).hexdigest()


class _Reader:
    def __init__(self, root: Path, endings: Collection[str]) -> None:
        self.root, self.endings = root, frozenset(endings)
        self.files: dict[str, SourceFile] = {}
        self.left_out: list[tuple[str, str]] = []
        self.skipped: list[str] = []
        self.size = self.lines = 0

    def _name(self, path: str | Path) -> str:
        return Path(path).relative_to(self.root).as_posix()

    def _unreadable(self, error: OSError) -> None:
        self.left_out.append((self._name(error.filename or self.root), "FOLDER_NOT_READABLE"))

    def _enters(self, folder: Path) -> bool:
        never = folder.name.startswith(".") or folder.name in SKIP_DIRS
        if not never and is_link(folder):
            self.left_out.append((self._name(folder), "FOLDER_IS_A_LINK"))
            return False
        if never or os.path.lexists(folder / "pyvenv.cfg"):
            if folder.name != "__pycache__":  # holds no source files; naming it would hide the others
                self.skipped.append(self._name(folder))
            return False
        return True

    def read(self) -> Project:
        for here, names, files in os.walk(self.root, onerror=self._unreadable):
            names[:] = [name for name in sorted(names) if self._enters(Path(here) / name)]
            for name in sorted(files):
                if os.path.splitext(name)[1].lower() in self.endings:
                    self._take(Path(here) / name)
        return Project(self.files, tuple(self.left_out), tuple(self.skipped))

    def _take(self, path: Path) -> None:
        name = self._name(path)
        data, problem = _content(path)
        problem = problem or ("FILE_NAME_NOT_USABLE" if not safe_path(name) else _unusable(data))
        if problem:
            self.left_out.append((name, problem))
            return
        self.size += len(data)
        self.lines += 1 + data.count(b"\n") + data.count(b"\r")
        if len(self.files) >= FILES_MAX or self.size > BYTES_MAX or self.lines > LINES_MAX:
            raise ToolRefused("CODE_FILES_TOO_MANY", f"{FILES_MAX} / {BYTES_MAX // 1024**2} MiB / {LINES_MAX}")
        self.files[name] = SourceFile(name, data)


def _content(path: Path) -> tuple[bytes, str | None]:
    """The bytes of a plain file. What is opened must be what was looked at, so a link put there in between is not followed."""
    try:
        seen = os.lstat(path)
        if is_link(path):
            return b"", "FILE_IS_A_LINK"
        if not stat.S_ISREG(seen.st_mode):
            return b"", "FILE_NOT_READABLE"
        with open(path, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (seen.st_dev, seen.st_ino):
                return b"", "FILE_IS_A_LINK"
            data = stream.read(FILE_MAX + 1)
    except OSError:
        return b"", "FILE_NOT_READABLE"
    return (b"", "FILE_TOO_LARGE") if len(data) > FILE_MAX else (data, None)


def _unusable(data: bytes) -> str | None:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "FILE_NOT_UTF8"
    if "\0" in text:
        return "FILE_NOT_UTF8"
    return "FILE_LOOKS_LIKE_IT_HOLDS_A_KEY" if secret_shaped([data]) else None


def read_project(root: Path, endings: Collection[str]) -> Project:
    found = _Reader(root, endings).read()
    if not found.files:
        raise ToolRefused("CODE_FILES_NOT_FOUND", ", ".join(sorted(endings)))
    return found
