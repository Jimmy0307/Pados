# SPDX-License-Identifier: AGPL-3.0-only
"""Pictures from outside: a file a person hands over, or one in the folder of a project."""
from __future__ import annotations

import hashlib
import os
import stat
import unicodedata
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from pados.config import Settings
from pados.pictures.contract import MAX_BYTES, Picture, PictureRefused, prepare, to_turn
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.staging import scan

ENDINGS = (".png", ".jpg", ".jpeg")
MAX_LISTED, MAX_DEPTH = 200, 6
NAME_CHARS, PATH_CHARS = 160, 400
_SKIPPED = frozenset({".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__", ".tox", ".mypy_cache"})


@dataclass(frozen=True)
class Received:
    """``source_sha256`` is of the file as it came. The knowledge base may know that file under a stricter level."""

    picture: Picture
    source_sha256: str


def shown_name(raw: str) -> str:
    """The last part of a file name without control characters. It is a label for people and is never sent."""
    last = raw.replace("\\", "/").rsplit("/", 1)[-1]
    clean = "".join(char for char in last if unicodedata.category(char)[0] != "C").strip()
    return clean[-NAME_CHARS:] or "picture"


def receive(settings: Settings, data: bytes) -> Received:
    """Checked by the configured malware scanner, if there is one, and rebuilt without its metadata."""
    _scanned(settings, data)
    return Received(prepare(data), hashlib.sha256(data).hexdigest())


def receive_to_turn(settings: Settings, data: bytes) -> Received:
    """The same for the page, which draws the picture upright and attaches what it drew."""
    _scanned(settings, data)
    return Received(to_turn(data), hashlib.sha256(data).hexdigest())


def _scanned(settings: Settings, data: bytes) -> None:
    try:
        if data:
            scan(settings, data)
    except KnowledgeError as exc:
        raise PictureRefused("PICTURE_MALWARE_FOUND" if exc.code == "KNOWLEDGE_MALWARE_FOUND"
                             else "PICTURE_SCAN_UNAVAILABLE", exc.status) from None


async def read_stream(stream: AsyncIterator[bytes]) -> bytes:
    """The whole body, given up as soon as it is longer than a picture may be."""
    data = bytearray()
    async for block in stream:
        if len(data) + len(block) > MAX_BYTES:
            raise PictureRefused("PICTURE_TOO_LARGE", 413)
        data += block
    return bytes(data)


# --- the folder of a project ------------------------------------------------------------------------------------------
def _is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _parts(raw: str) -> tuple[str, ...]:
    parts = PurePosixPath(raw).parts
    if not raw or len(raw) > PATH_CHARS or raw.startswith("/") or any(char in raw for char in '\\:\x00') \
            or len(parts) > MAX_DEPTH or any(part in {".", ".."} or part.startswith(".") or part in _SKIPPED
                                             or part != part.rstrip(". ") for part in parts) \
            or not raw.lower().endswith(ENDINGS):
        raise PictureRefused("PICTURE_PATH_INVALID")
    return parts


def read_file(root: Path, relative: str) -> bytes:
    """One picture file of the project. No part of the way may be a link, and the file must lie inside the folder."""
    current = root = root.resolve()
    for part in _parts(relative):
        current = current / part
        if _is_link(current):
            raise PictureRefused("PICTURE_PATH_INVALID", 403)
    try:
        if root not in current.resolve().parents:
            raise PictureRefused("PICTURE_PATH_INVALID", 403)
        with current.open("rb") as source:
            status = os.fstat(source.fileno())
            if not stat.S_ISREG(status.st_mode):
                raise PictureRefused("PICTURE_NOT_FOUND", 404)
            data = source.read(MAX_BYTES + 1)
    except OSError:
        raise PictureRefused("PICTURE_NOT_FOUND", 404) from None
    if len(data) > MAX_BYTES:
        raise PictureRefused("PICTURE_TOO_LARGE", 413)
    return data


def list_files(root: Path) -> dict[str, Any]:
    """The picture files by their ending, links never followed. Whether one really is a picture shows when it is read."""
    found: list[dict[str, Any]] = []
    root = root.resolve()
    for directory, folders, names in os.walk(root):
        base = Path(directory)
        depth = len(base.relative_to(root).parts)
        folders[:] = sorted(name for name in folders if name not in _SKIPPED and not name.startswith(".")
                            and depth + 2 <= MAX_DEPTH and not _is_link(base / name))
        for name in sorted(names):
            if name.startswith(".") or not name.lower().endswith(ENDINGS) or _is_link(base / name):
                continue
            if len(found) >= MAX_LISTED:
                return {"files": found, "truncated": True}
            try:
                status = (base / name).stat()
            except OSError:
                continue
            found.append({"path": (base / name).relative_to(root).as_posix(), "size": status.st_size,
                          "too_large": status.st_size > MAX_BYTES,
                          "modified_at": datetime.fromtimestamp(status.st_mtime, UTC).isoformat()})
    return {"files": found, "truncated": False}
