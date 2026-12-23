# SPDX-License-Identifier: AGPL-3.0-only
"""The entries inside an encrypted backup: names, sizes and digests are part of the encrypted content.

One entry is ``name length | name | (block length | block)... | 0``. Blocks let a database dump of unknown size be
written while ``pg_dump`` still runs. The manifest is the last entry, so a set without one was never finished.
"""
from __future__ import annotations

import hashlib
import struct
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO, Protocol

from pados.install.backup_errors import BackupError

BLOCK_BYTES = 1024 * 1024
_MAX_NAME = 32 * 1024
_LENGTH = struct.Struct(">I")


class Sink(Protocol):
    def write(self, data: bytes) -> None: ...


@dataclass(frozen=True)
class Entry:
    name: str
    blocks: Iterator[bytes]


def add(sink: Sink, name: str, blocks: Iterable[bytes]) -> dict[str, Any]:
    """Write one entry; returns its manifest line."""
    try:
        encoded = name.encode("utf-8", "surrogateescape")  # Linux allows names that are not UTF-8
    except UnicodeEncodeError:
        raise BackupError("BACKUP_FILE_NAME_NOT_SUPPORTED") from None
    digest, size = hashlib.sha256(), 0
    if not 0 < len(encoded) <= _MAX_NAME:
        raise BackupError("BACKUP_FILE_NAME_TOO_LONG")
    sink.write(_LENGTH.pack(len(encoded)) + encoded)
    for block in blocks:
        for start in range(0, len(block), BLOCK_BYTES):
            part = block[start:start + BLOCK_BYTES]
            sink.write(_LENGTH.pack(len(part)) + part)
            digest.update(part)
            size += len(part)
    sink.write(_LENGTH.pack(0))
    return {"path": name, "bytes": size, "sha256": digest.hexdigest()}


def file_blocks(handle: BinaryIO) -> Iterator[bytes]:
    while block := handle.read(BLOCK_BYTES):
        yield block


class _Reader:
    def __init__(self, chunks: Iterator[bytes]) -> None:
        self._chunks, self._buffer = chunks, bytearray()

    def at_end(self) -> bool:
        while not self._buffer:
            following = next(self._chunks, None)
            if following is None:
                return True
            self._buffer += following
        return False

    def take(self, size: int) -> bytes:
        while len(self._buffer) < size:
            following = next(self._chunks, None)
            if following is None:
                raise BackupError("BACKUP_FORMAT_INVALID")
            self._buffer += following
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    def length(self, limit: int) -> int:
        value = int(_LENGTH.unpack(self.take(_LENGTH.size))[0])
        if value > limit:
            raise BackupError("BACKUP_FORMAT_INVALID")
        return value

    def blocks(self) -> Iterator[bytes]:
        while size := self.length(BLOCK_BYTES):
            yield self.take(size)


def entries(chunks: Iterator[bytes]) -> Iterator[Entry]:
    """Every entry in order. What the caller does not read of an entry is read here, so nothing goes unchecked."""
    reader = _Reader(chunks)
    while not reader.at_end():
        try:
            name = reader.take(reader.length(_MAX_NAME)).decode("utf-8", "surrogateescape")
        except UnicodeDecodeError:
            raise BackupError("BACKUP_FORMAT_INVALID") from None
        blocks = reader.blocks()
        yield Entry(name, blocks)
        for _ in blocks:
            pass
