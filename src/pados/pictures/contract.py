# SPDX-License-Identifier: AGPL-3.0-only
"""The call contract for pictures: PNG or JPEG, known by its bytes, bounded, and rebuilt without its metadata.

``prepare`` keeps only the parts of a file that a decoder needs to show it. Everything else is dropped by default:
place, camera, author, comments, thumbnails, colour profiles, further frames and anything behind the end of the
picture. Of the camera data only the orientation is written again, because the picture would lie on its side without
it. What PADOS stores, digests, shows and sends is this rebuilt file, so there is no second copy with the metadata.

A picture is data. Nothing in PADOS reads text inside a picture as an instruction.
"""
from __future__ import annotations

import base64
import hashlib
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 24_000_000
MAX_SIDE = 12_000
MAX_PICTURES = 4  # of one question or one step
PNG, JPEG = "image/png", "image/jpeg"
SUFFIXES = {PNG: ".png", JPEG: ".jpg"}

_PNG_HEAD = b"\x89PNG\r\n\x1a\n"
_PNG_KEPT = frozenset({b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"})
_PNG_DEPTHS = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
_SOI, _EOI, _SOS, _APP1, _APP14 = 0xD8, 0xD9, 0xDA, 0xE1, 0xEE
_FRAMES = frozenset({0xC0, 0xC1, 0xC2})  # baseline, extended and progressive; what model runtimes decode
_JPEG_KEPT = _FRAMES | {0xC4, 0xDB, 0xDD, _SOS}
_ORIENTATION = 0x0112


class PictureRefused(ValueError):
    """``code`` is closed and carries nothing of the picture."""

    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(code)
        self.code, self.status = code, status


@dataclass(frozen=True)
class Picture:
    media_type: str
    width: int
    height: int
    data: bytes = field(repr=False)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @property
    def base64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")

    @property
    def data_uri(self) -> str:
        return f"data:{self.media_type};base64,{self.base64}"


def prepare(data: bytes) -> Picture:
    """The picture without its metadata, or ``PictureRefused``. The name of a file is never looked at."""
    if not data:
        raise PictureRefused("PICTURE_EMPTY")
    if len(data) > MAX_BYTES:
        raise PictureRefused("PICTURE_TOO_LARGE", 413)
    if data.startswith(_PNG_HEAD):
        return _png(data)
    if data.startswith(b"\xff\xd8\xff"):
        return _jpeg(data)
    raise PictureRefused("PICTURE_FORMAT_NOT_SUPPORTED", 415)


def verified(data: bytes, sha256: str) -> Picture:
    """A stored picture, checked again: the same bytes, and still nothing in it that ``prepare`` would remove."""
    if hashlib.sha256(data).hexdigest() != sha256:
        raise PictureRefused("PICTURE_CHANGED", 409)
    found = prepare(data)
    if found.data != data:
        raise PictureRefused("PICTURE_CHANGED", 409)
    return found


def _sized(width: int, height: int) -> tuple[int, int]:
    if width < 1 or height < 1:
        raise PictureRefused("PICTURE_DAMAGED")
    if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
        raise PictureRefused("PICTURE_TOO_MANY_PIXELS", 413)
    return width, height


# --- PNG --------------------------------------------------------------------------------------------------------------
def _chunks(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    at = len(_PNG_HEAD)
    while at + 12 <= len(data):
        length = int.from_bytes(data[at:at + 4], "big")
        kind, end = data[at + 4:at + 8], at + 8 + length
        if end + 4 > len(data) or zlib.crc32(data[at + 4:end]) != int.from_bytes(data[end:end + 4], "big"):
            raise PictureRefused("PICTURE_DAMAGED")
        yield kind, data[at + 8:end]
        if kind == b"IEND":
            return
        at = end + 4
    raise PictureRefused("PICTURE_DAMAGED")


def png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _png(data: bytes) -> Picture:
    chunks = [(kind, body) for kind, body in _chunks(data) if kind in _PNG_KEPT]
    names = [kind for kind, _ in chunks]
    if names[0] != b"IHDR" or names.count(b"IHDR") != 1 or b"IDAT" not in names or len(chunks[0][1]) != 13:
        raise PictureRefused("PICTURE_DAMAGED")
    width, height, depth, colour, packing, filtering, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    if depth not in _PNG_DEPTHS.get(colour, set()) or packing or filtering or interlace > 1 \
            or (colour == 3 and b"PLTE" not in names):
        raise PictureRefused("PICTURE_DAMAGED")
    _sized(width, height)
    return Picture(PNG, width, height, _PNG_HEAD + b"".join(png_chunk(kind, body) for kind, body in chunks))


# --- JPEG -------------------------------------------------------------------------------------------------------------
def _next_marker(data: bytes, at: int) -> int:
    """The end of the coded picture data that begins at ``at``: the place of the next real marker."""
    while (at := data.find(b"\xff", at)) != -1 and at + 1 < len(data):
        if data[at + 1] != 0 and not 0xD0 <= data[at + 1] <= 0xD7 and data[at + 1] != 0xFF:
            return at
        at += 1 if data[at + 1] == 0xFF else 2
    raise PictureRefused("PICTURE_DAMAGED")


def _segments(data: bytes) -> Iterator[tuple[int, bytes, bytes]]:
    """Each marker with its body and, after a start of scan, the coded data behind it."""
    at = 2
    while at + 1 < len(data):
        if data[at] != 0xFF:
            raise PictureRefused("PICTURE_DAMAGED")
        marker = data[at + 1]
        if marker == 0xFF:  # a fill byte
            at += 1
            continue
        if marker == _EOI:
            return
        length = int.from_bytes(data[at + 2:at + 4], "big")
        end = at + 2 + length
        if length < 2 or end > len(data):
            raise PictureRefused("PICTURE_DAMAGED")
        body, coded = data[at + 4:end], b""
        at = end
        if marker == _SOS:
            at = _next_marker(data, end)
            coded = data[end:at]
        yield marker, body, coded
    raise PictureRefused("PICTURE_DAMAGED")


def _orientation(body: bytes) -> int:
    """1 to 8 from camera data; 1 when it says nothing usable."""
    if not body.startswith(b"Exif\x00\x00") or body[6:8] not in {b"II", b"MM"}:
        return 1
    order, tiff = "<" if body[6:8] == b"II" else ">", body[6:]
    try:
        start = struct.unpack_from(order + "I", tiff, 4)[0]
        for index in range(min(struct.unpack_from(order + "H", tiff, start)[0], 200)):
            tag, kind, count, value = struct.unpack_from(order + "HHIH", tiff, start + 2 + 12 * index)
            if tag == _ORIENTATION and kind == 3 and count == 1:
                return int(value) if 1 <= value <= 8 else 1
    except struct.error:
        return 1
    return 1


def _segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def _camera_data(orientation: int) -> bytes:
    entry = struct.pack(">HHIHH", _ORIENTATION, 3, 1, orientation, 0)
    return _segment(_APP1, b"Exif\x00\x00MM\x00\x2a" + struct.pack(">IH", 8, 1) + entry + struct.pack(">I", 0))


def _jpeg(data: bytes) -> Picture:
    size: tuple[int, int] | None = None
    orientation, scans, kept = 1, 0, bytearray()
    for marker, body, coded in _segments(data):
        if marker == _APP1 and orientation == 1:
            orientation = _orientation(body)
        elif marker == _APP14 and body.startswith(b"Adobe") and len(body) >= 12:
            kept += _segment(_APP14, body[:12])  # says how the colours are stored
        elif 0xC0 <= marker <= 0xCF and marker not in _JPEG_KEPT:
            raise PictureRefused("PICTURE_FORMAT_NOT_SUPPORTED", 415)
        elif marker in _JPEG_KEPT:
            if marker in _FRAMES:
                if size is not None or len(body) < 6:
                    raise PictureRefused("PICTURE_DAMAGED")
                height, width = struct.unpack_from(">HH", body, 1)
                size = _sized(width, height)
            scans += marker == _SOS
            kept += _segment(marker, body) + coded
    if size is None or not scans:
        raise PictureRefused("PICTURE_DAMAGED")
    head = _camera_data(orientation) if orientation != 1 else b""
    return Picture(JPEG, *size, bytes((0xFF, _SOI)) + head + bytes(kept) + bytes((0xFF, _EOI)))
