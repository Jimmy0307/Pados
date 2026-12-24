# SPDX-License-Identifier: AGPL-3.0-only
"""The two spellings of DXF, text and binary, as one stream of (group code, value).

A value of a text file stays the bytes of its line; a binary file gives numbers as numbers. Nothing is decoded here,
because the header that names the code page is itself part of the stream.
"""
from __future__ import annotations

import io
import math
import struct
from collections.abc import Iterator

from pados.packs.drawings.errors import DrawingError

Value = bytes | int | float
Tag = tuple[int, Value]
BINARY = b"AutoCAD Binary DXF\r\n\x1a\x00"
MAX_TAGS = 12_000_000
LARGEST = 1e15  # a coordinate beyond this is no length anybody drew; programs write 1e20 for "not set"
COMMENT = 999
_CHUNKS = frozenset({*range(310, 320), 1004})
_SHAPES = ((range(10, 60), "<d"), (range(110, 150), "<d"), (range(210, 240), "<d"), (range(460, 470), "<d"),
           (range(1010, 1060), "<d"), (range(60, 80), "<h"), (range(170, 180), "<h"), (range(270, 290), "<h"),
           (range(370, 390), "<h"), (range(400, 410), "<h"), (range(1060, 1071), "<h"), (range(90, 100), "<i"),
           (range(420, 430), "<i"), (range(440, 460), "<i"), (range(1071, 1072), "<i"), (range(160, 170), "<q"),
           (range(290, 300), "<b"))
_NUMBERS = {code: struct.Struct(shape) for codes, shape in _SHAPES for code in codes}


def tags(data: bytes) -> Iterator[Tag]:
    if data.startswith(BINARY):
        return _binary(data)
    if b"\0" in data[:1024]:
        raise DrawingError("DRAWING_FORMAT_NOT_READ")
    return _text(data.removeprefix(b"\xef\xbb\xbf"))


def _text(data: bytes) -> Iterator[Tag]:
    if b"\n" not in data:
        data = data.replace(b"\r", b"\n")
    lines = io.BytesIO(data)
    count = 0
    for line in lines:
        value = lines.readline()
        if not value:
            return  # cut off in the middle; the missing EOF tells the reader
        count += 1
        if count > MAX_TAGS:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        try:
            code = int(line)
        except ValueError:
            raise DrawingError("DRAWING_DAMAGED") from None
        if code != COMMENT:
            yield code, value.rstrip(b"\r\n")


def _binary(data: bytes) -> Iterator[Tag]:
    """Group codes are two bytes since AutoCAD R13. Before that one byte, with 255 in front of a two-byte code."""
    at, end = len(BINARY), len(data)
    short = data[at:at + 2] != b"\0\0"
    for count in range(MAX_TAGS + 1):
        if at + (1 if short else 2) > end:
            return
        if short and data[at] != 255:
            code, at = data[at], at + 1
        else:
            at += 1 if short else 0
            if at + 2 > end:
                return
            code, at = int.from_bytes(data[at:at + 2], "little"), at + 2
        number = _NUMBERS.get(code)
        value: Value
        if number is not None:
            if at + number.size > end:
                return
            value, at = number.unpack_from(data, at)[0], at + number.size
        elif code in _CHUNKS:
            if at >= end:
                return
            value, at = b"", at + 1 + data[at]  # pictures and other data that this reader has no use for
        else:
            stop = data.find(b"\0", at)
            if stop < 0:
                return
            value, at = data[at:stop], stop + 1
        if code != COMMENT:
            yield code, value
    raise DrawingError("DRAWING_TOO_COMPLEX")


def real(value: Value | None, default: float = 0.0) -> float | None:
    """A usable number, or None: not a number, infinite, or too large for a drawing."""
    if value is None:
        return default
    try:
        found = float(value)
    except (ValueError, OverflowError):
        return None
    return found if math.isfinite(found) and abs(found) <= LARGEST else None


def whole(value: Value | None, default: int = 0) -> int:
    """An integer in the range of the file format; anything else counts as not given."""
    found = real(value, float(default))
    return int(found) if found is not None and abs(found) < 2**31 else default
