# SPDX-License-Identifier: AGPL-3.0-only
"""``pados.ico`` drawn from the shapes of ``web/public/pados-icon.svg``. Python standard library only; same input, same file."""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

_BACKGROUND, _LINE = (0x19, 0x3F, 0x35), (0xD8, 0xE4, 0xD7)
_SEGMENTS = ((22, 64, 52, 64), (76, 42, 104, 42), (76, 86, 104, 86), (52, 64, 76, 42), (52, 64, 76, 86))
_CIRCLES = ((22, 64, 9, (0xD9, 0xA6, 0x5A)), (52, 64, 10, (0xF5, 0xF1, 0xE5)), (104, 42, 9, (0x80, 0xA9, 0x97)),
            (104, 86, 9, (0x80, 0xA9, 0x97)))
_VIEW, _CORNER, _HALF_LINE, _SAMPLES = 128, 28, 2.5, 4


def _near_segment(x: float, y: float, segment: tuple[int, int, int, int]) -> bool:
    ax, ay, bx, by = segment
    dx, dy = bx - ax, by - ay
    along = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
    return (x - ax - along * dx) ** 2 + (y - ay - along * dy) ** 2 <= _HALF_LINE**2


def _color(x: float, y: float) -> tuple[int, int, int] | None:
    cx, cy = max(_CORNER, min(_VIEW - _CORNER, x)), max(_CORNER, min(_VIEW - _CORNER, y))
    if (x - cx) ** 2 + (y - cy) ** 2 > _CORNER**2:
        return None
    for px, py, radius, color in reversed(_CIRCLES):
        if (x - px) ** 2 + (y - py) ** 2 <= radius**2:
            return color
    return _LINE if any(_near_segment(x, y, segment) for segment in _SEGMENTS) else _BACKGROUND


def _pixel(column: int, row: int, size: int) -> tuple[int, int, int, int]:
    step = _VIEW / size / _SAMPLES
    samples = [_color((column * _SAMPLES + i + 0.5) * step, (row * _SAMPLES + j + 0.5) * step)
               for i in range(_SAMPLES) for j in range(_SAMPLES)]
    seen = [color for color in samples if color is not None]
    if not seen:
        return 0, 0, 0, 0
    red, green, blue = (sum(color[k] for color in seen) // len(seen) for k in range(3))
    return red, green, blue, 255 * len(seen) // len(samples)


def _bitmap(rows: list[list[tuple[int, int, int, int]]]) -> bytes:
    size = len(rows)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = b"".join(bytes((b, g, r, a)) for row in reversed(rows) for r, g, b, a in row)
    return header + pixels + bytes(((size + 31) // 32 * 4) * size)


def _png(rows: list[list[tuple[int, int, int, int]]]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = b"".join(b"\0" + b"".join(bytes(pixel) for pixel in row) for row in rows)
    header = struct.pack(">IIBBBBB", len(rows), len(rows), 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def write_icon(target: Path) -> None:
    images = []
    for size in (16, 32, 48, 256):
        rows = [[_pixel(column, row, size) for column in range(size)] for row in range(size)]
        images.append((size, _png(rows) if size == 256 else _bitmap(rows)))
    offset = 6 + 16 * len(images)
    directory = struct.pack("<HHH", 0, 1, len(images))
    for size, data in images:
        directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    target.write_bytes(directory + b"".join(data for _, data in images))
