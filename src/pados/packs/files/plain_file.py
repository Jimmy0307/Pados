# SPDX-License-Identifier: AGPL-3.0-only
"""The bytes of one file of a project, read only when it is a file of that project and nothing else.

What is opened must be what was looked at: a link that is put in the place of the file or of a folder above it is not
followed. A file with a second name (a hard link) can be a file from anywhere on the disk, and nothing in the file says from
where, so it is refused as well. Only that one file: the rest of the project stays usable.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from pados.packs.files.errors import ReadError


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _same(one: os.stat_result, other: os.stat_result) -> bool:
    return (one.st_dev, one.st_ino) == (other.st_dev, other.st_ino)


def _below(root: Path, path: Path) -> list[Path]:
    """The folders between ``root`` and ``path``."""
    return [root.joinpath(*path.relative_to(root).parts[:depth]) for depth in range(1, len(path.relative_to(root).parts))]


def plain_bytes(root: Path, path: Path, limit: int) -> bytes:
    """At most ``limit + 1`` bytes, so that the caller sees when a file is too large. ``ReadError`` with a closed code."""
    try:
        seen = os.lstat(path)
        if _is_link(path):
            raise ReadError("FILE_IS_A_LINK")
        if not stat.S_ISREG(seen.st_mode):
            raise ReadError("FILE_NOT_READABLE")
        with open(path, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not _same(opened, seen) or any(map(_is_link, _below(root, path))) or not _same(opened, os.lstat(path)):
                raise ReadError("FILE_IS_A_LINK")
            if opened.st_nlink > 1:
                raise ReadError("FILE_HAS_A_SECOND_NAME")
            return stream.read(limit + 1)
    except OSError:
        raise ReadError("FILE_NOT_READABLE") from None
