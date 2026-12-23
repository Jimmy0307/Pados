# SPDX-License-Identifier: AGPL-3.0-only
"""Small synthetic pictures made here byte by byte. No photograph and no real place."""
from __future__ import annotations

import struct
import zlib

from pados.pictures.contract import png_chunk

PLACE = b"GPS 12.345 N 67.890 E"


def png(width: int = 8, height: int = 6, *extra: tuple[bytes, bytes], tail: bytes = b"") -> bytes:
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = zlib.compress(b"".join(b"\x00" + b"\xc0\x20\x20" * width for _ in range(height)))
    return b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", head) + b"".join(png_chunk(k, b) for k, b in extra) \
        + png_chunk(b"IDAT", rows) + png_chunk(b"IEND", b"") + tail


def segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def coded_png(width: int, height: int, depth: int, colour: int, body: bytes, *chunks: tuple[bytes, bytes],
              interlace: int = 0) -> bytes:
    """A PNG whose IDAT is ``body``, to say exactly what is wrong or right with it."""
    head = struct.pack(">IIBBBBB", width, height, depth, colour, 0, 0, interlace)
    return b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", head) + b"".join(png_chunk(k, b) for k, b in chunks) \
        + png_chunk(b"IDAT", body) + png_chunk(b"IEND", b"")


def camera_data(orientation: int, order: str = "<") -> bytes:
    """Orientation and a place, as a telephone writes them."""
    entries = [(0x010E, 2, len(PLACE), 100), (0x0112, 3, 1, orientation)]
    packed = b"".join(struct.pack(order + "HHI", tag, kind, count) + (
        struct.pack(order + "HH", value, 0) if kind == 3 else struct.pack(order + "I", value)) for tag, kind, count, value in entries)
    tiff = (b"II*\x00" if order == "<" else b"MM\x00*") + struct.pack(order + "IH", 8, len(entries)) + packed + b"\0" * 4
    return b"Exif\x00\x00" + tiff.ljust(100, b"\0") + PLACE


def jpeg(width: int = 8, height: int = 6, *, orientation: int | None = 1, order: str = "<", frame: int = 0xC0,
         tail: bytes = b"") -> bytes:
    """The structure of a JPEG file. Its coded data is not a real picture; the contract does not decode."""
    camera = segment(0xE1, camera_data(orientation, order)) if orientation is not None else b""
    sof = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + segment(0xE0, b"JFIF\x00" + b"\0" * 9) + camera + segment(0xFE, b"comment " + PLACE) \
        + segment(0xDB, b"\0" * 65) + segment(frame, sof) + segment(0xC4, b"\0\1" + b"\0" * 16) \
        + segment(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\x12\xff\x00\x34\xff\xd0\x56" + b"\xff\xd9" + tail
