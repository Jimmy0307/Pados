# SPDX-License-Identifier: AGPL-3.0-only
"""The few facts PADOS reads from a GGUF header: whether a file is one part of a split model, and which part.

Only scalar metadata is returned. Everything is bounded, because the file is input that PADOS did not write: a header that
is malformed, truncated or larger than the limits raises ``GgufError`` and is never partly trusted. The weights are not
read here.
"""
from __future__ import annotations

import re
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

GGUF_MAGIC = b"GGUF"
MAX_PARTS = 64
_MAX_KEYS = 4096
_MAX_STRING = 1 << 20
_MAX_ELEMENTS = 1 << 22
_MAX_HEADER_BYTES = 1 << 28
_SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
_STRING, _ARRAY = 8, 9
_SPLIT_NAME = re.compile(r"^(?P<stem>.+)-(?P<part>\d{5})-of-(?P<count>\d{5})\.gguf$", re.IGNORECASE)


class GgufError(ValueError):
    """The header is not one PADOS can rely on."""


@dataclass(frozen=True)
class SplitName:
    stem: str
    part: int
    count: int
    suffix: str

    def names(self) -> tuple[str, ...]:
        return tuple(f"{self.stem}-{index:05d}-of-{self.count:05d}{self.suffix}" for index in range(1, self.count + 1))


def split_name(filename: str) -> SplitName | None:
    match = _SPLIT_NAME.match(filename)
    if match is None:
        return None
    return SplitName(match["stem"], int(match["part"]), int(match["count"]), filename[-5:])


class _Reader:
    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle
        self._left = _MAX_HEADER_BYTES

    def take(self, size: int) -> bytes:
        self._left -= size
        data = self._handle.read(size) if self._left >= 0 else b""
        if len(data) != size:
            raise GgufError("GGUF_HEADER_TRUNCATED_OR_TOO_LARGE")
        return data

    def scalar(self, layout: str) -> int | float | bool:
        value: int | float | bool = struct.unpack(layout, self.take(struct.calcsize(layout)))[0]
        return value

    def count(self, limit: int) -> int:
        value = int(self.scalar("<Q"))
        if value > limit:
            raise GgufError("GGUF_HEADER_LIMIT_EXCEEDED")
        return value

    def string(self) -> str:
        return self.take(self.count(_MAX_STRING)).decode("utf-8", "replace")

    def skip_array(self) -> None:
        kind, length = int(self.scalar("<I")), self.count(_MAX_ELEMENTS)
        if kind in _SCALARS:
            self.take(struct.calcsize(_SCALARS[kind]) * length)
        elif kind == _STRING:
            for _ in range(length):
                self.take(self.count(_MAX_STRING))
        else:
            raise GgufError("GGUF_ARRAY_TYPE_UNSUPPORTED")


def read_metadata(handle: BinaryIO) -> Mapping[str, int | float | bool | str]:
    """The scalar and string metadata of an open GGUF file, from its start."""
    reader = _Reader(handle)
    if reader.take(4) != GGUF_MAGIC or int(reader.scalar("<I")) not in (2, 3):
        raise GgufError("GGUF_FORMAT_UNSUPPORTED")
    reader.scalar("<Q")  # tensor count
    found: dict[str, int | float | bool | str] = {}
    for _ in range(reader.count(_MAX_KEYS)):
        key, kind = reader.string(), int(reader.scalar("<I"))
        if kind in _SCALARS:
            found[key] = reader.scalar(_SCALARS[kind])
        elif kind == _STRING:
            found[key] = reader.string()
        elif kind == _ARRAY:
            reader.skip_array()
        else:
            raise GgufError("GGUF_VALUE_TYPE_UNSUPPORTED")
    return found


def split_parts(first: Path) -> tuple[Path, ...]:
    """Every file of the model that ``first`` starts; a single file is its own only part.

    A runtime is started with part 1, so any other part is refused. Existence and content are checked by the caller."""
    name = split_name(first.name)
    if name is None:
        return (first,)
    if name.part != 1 or not 2 <= name.count <= MAX_PARTS:
        raise GgufError("GGUF_SPLIT_NAME_INVALID")
    return tuple(first.with_name(item) for item in name.names())


def check_split_part(handle: BinaryIO, index: int, count: int) -> None:
    """The header itself must say that this is part ``index`` (from 0) of ``count``; the file name alone proves nothing."""
    metadata = read_metadata(handle)
    if metadata.get("split.no") != index or metadata.get("split.count") != count:
        raise GgufError("GGUF_SPLIT_PART_MISMATCH")
