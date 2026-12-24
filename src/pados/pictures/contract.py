# SPDX-License-Identifier: AGPL-3.0-only
"""The call contract for pictures: PNG or JPEG, known by its bytes, bounded, and rebuilt without its metadata.

``prepare`` keeps only the parts of a file that a decoder needs to show it. Everything else is dropped by default:
place, camera, author, comments, thumbnails, colour profiles, further frames and anything behind the end of the
picture. What PADOS stores, digests, shows and sends is this rebuilt file, so there is no second copy with metadata.

A file may say that a viewer has to turn it. Browsers do so and model runtimes do not, so the model would see another
picture than the person. ``prepare`` refuses such a file. PADOS has no decoder on the server: the page draws the
picture upright and hands that over, for which ``to_turn`` gives it a copy that has nothing left but the orientation.

NOT FOUND HERE: data hidden in the coded pixels themselves, or in the values of a JPEG table. That needs a decoder.

A picture is data. Nothing in PADOS reads text inside a picture as an instruction.
"""
from __future__ import annotations

import base64
import hashlib
import re
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 24_000_000
MAX_SIDE = 12_000
MAX_PICTURES = 4  # of one question or one step
PNG, JPEG = "image/png", "image/jpeg"
SUFFIXES = {PNG: ".png", JPEG: ".jpg"}

_PNG_HEAD = b"\x89PNG\r\n\x1a\n"
_PNG_START = len(_PNG_HEAD) + 25  # behind IHDR
_EXIF = b"Exif\x00\x00"
_PNG_KEPT = frozenset({b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"})
_PNG_DEPTHS = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
_SOI, _EOI, _SOS, _APP1, _APP14 = 0xD8, 0xD9, 0xDA, 0xE1, 0xEE
_FRAMES = frozenset({0xC0, 0xC1, 0xC2})  # baseline, extended and progressive; what model runtimes decode
_JPEG_KEPT = _FRAMES | {0xC4, 0xDB, 0xDD, _SOS}
_ORIENTATION = 0x0112
TURNED = "PICTURE_LIES_ON_ITS_SIDE"
_PNG_CHUNKS, _JPEG_SEGMENTS, _JPEG_SCANS = 10_000, 5_000, 100  # far more than any real file has
_BLOCK = 1 << 20
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
_FILL = re.compile(rb"\xff+")
_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")  # not a stuffed byte, a restart or a fill byte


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
    """The upright picture without its metadata, or ``PictureRefused``. The name of a file is never looked at."""
    found, orientation = _rebuilt(data)
    if orientation != 1:
        raise PictureRefused(TURNED)
    return found


def to_turn(data: bytes) -> Picture:
    """For the page only: without its metadata, but still with the orientation that a browser follows. No model gets
    it, because ``prepare`` refuses it again."""
    found, orientation = _rebuilt(data)
    if orientation == 1:
        return found
    tiff = _camera_data(orientation)
    at, part = (2, _segment(_APP1, _EXIF + tiff)) if found.media_type == JPEG else (_PNG_START, png_chunk(b"eXIf", tiff))
    return replace(found, data=found.data[:at] + part + found.data[at:])


def _rebuilt(data: bytes) -> tuple[Picture, int]:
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


def _damaged(wrong: object = True) -> None:
    if wrong:
        raise PictureRefused("PICTURE_DAMAGED")


# --- the orientation in camera data -----------------------------------------------------------------------------------
def _orientation(tiff: bytes) -> int:
    """1 to 8 from camera data; 1 when it says nothing usable."""
    if tiff[:2] not in {b"II", b"MM"}:
        return 1
    order = "<" if tiff[:2] == b"II" else ">"
    try:
        start = struct.unpack_from(order + "I", tiff, 4)[0]
        for index in range(struct.unpack_from(order + "H", tiff, start)[0]):
            tag, kind, count, value = struct.unpack_from(order + "HHIH", tiff, start + 2 + 12 * index)
            if tag == _ORIENTATION and kind == 3 and count == 1:
                return int(value) if 1 <= value <= 8 else 1
    except struct.error:
        return 1
    return 1


def _camera_data(orientation: int) -> bytes:
    entry = struct.pack(">HHIHH", _ORIENTATION, 3, 1, orientation, 0)
    return b"MM\x00\x2a" + struct.pack(">IH", 8, 1) + entry + struct.pack(">I", 0)


# --- PNG --------------------------------------------------------------------------------------------------------------
def _chunks(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    at = len(_PNG_HEAD)
    for _ in range(_PNG_CHUNKS):
        length = int.from_bytes(data[at:at + 4], "big")
        kind, end = data[at + 4:at + 8], at + 8 + length
        _damaged(end + 4 > len(data) or zlib.crc32(data[at + 4:end]) != int.from_bytes(data[end:end + 4], "big"))
        yield kind, data[at + 8:end]
        if kind == b"IEND":
            return
        at = end + 4
    raise PictureRefused("PICTURE_DAMAGED")


def png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _coded_size(width: int, height: int, bits: int, interlaced: bool) -> int:
    """How many bytes the rows of these pixels are, each with its filter byte."""
    sizes = [((width - x + dx - 1) // dx, (height - y + dy - 1) // dy) for x, y, dx, dy in _ADAM7] \
        if interlaced else [(width, height)]
    return sum(rows * (1 + (columns * bits + 7) // 8) for columns, rows in sizes if columns > 0 and rows > 0)


def _only_pixels(parts: list[bytes], size: int) -> None:
    """The coded data is exactly the rows: nothing behind them, inside or outside the compressed stream."""
    reader, found, left = zlib.decompressobj(), 0, b"".join(parts)
    try:
        while left and not reader.eof and found <= size:
            found += len(reader.decompress(left, _BLOCK))
            left = reader.unconsumed_tail
    except zlib.error:
        raise PictureRefused("PICTURE_DAMAGED") from None
    _damaged(found != size or not reader.eof or reader.unused_data)


def _palette(names: list[bytes], parts: dict[bytes, bytes], colour: int, depth: int) -> None:
    before = names[1:names.index(b"IDAT")]
    entries, seen = len(parts.get(b"PLTE", b"")), parts.get(b"tRNS")
    _damaged(any(names.count(kind) > 1 or (kind in names and kind not in before) for kind in (b"PLTE", b"tRNS")))
    _damaged(colour == 3 and (not entries or entries % 3 or entries > 3 << depth))
    if seen is not None:
        _damaged(colour in {4, 6} or (not 1 <= len(seen) <= entries // 3 if colour == 3
                                      else len(seen) != (2 if colour == 0 else 6)))


def _png(data: bytes) -> tuple[Picture, int]:
    everything = list(_chunks(data))
    turned = [_orientation(body) for kind, body in everything if kind == b"eXIf"]
    chunks = [(kind, body) for kind, body in everything if kind in _PNG_KEPT]
    names = [kind for kind, _ in chunks]
    _damaged(names[0] != b"IHDR" or names.count(b"IHDR") != 1 or b"IDAT" not in names or len(chunks[0][1]) != 13
             or chunks[-1][1])
    width, height, depth, colour, packing, filtering, interlace = struct.unpack(">IIBBBBB", chunks[0][1])
    _damaged(depth not in _PNG_DEPTHS.get(colour, set()) or packing or filtering or interlace > 1)
    _sized(width, height)
    _palette(names, dict(chunks), colour, depth)
    _only_pixels([body for kind, body in chunks if kind == b"IDAT"],
                 _coded_size(width, height, depth * _CHANNELS[colour], bool(interlace)))
    kept = b"".join(png_chunk(kind, body) for kind, body in chunks if kind != b"PLTE" or colour == 3)
    return Picture(PNG, width, height, _PNG_HEAD + kept), next((one for one in turned if one != 1), 1)


# --- JPEG -------------------------------------------------------------------------------------------------------------
def _segments(data: bytes) -> Iterator[tuple[int, bytes, bytes]]:
    """Each marker with its body and, after a start of scan, the coded data behind it."""
    at = 2
    for _ in range(_JPEG_SEGMENTS):
        fill = _FILL.match(data, at)
        if fill is None or fill.end() >= len(data):
            break
        marker, at = data[fill.end()], fill.end() + 1
        if marker == _EOI:
            return
        length = int.from_bytes(data[at:at + 2], "big")
        end = at + length
        _damaged(length < 2 or end > len(data))
        body, coded, at = data[at + 2:end], b"", end
        if marker == _SOS:
            found = _MARKER.search(data, end)
            if found is None:
                break
            at = found.start()
            coded = data[end:at].rstrip(b"\xff")
        yield marker, body, coded
    raise PictureRefused("PICTURE_DAMAGED")


def _whole_tables(marker: int, body: bytes) -> bool:
    """Tables fill their segment exactly, so nothing else hides in it."""
    at = 0
    while at < len(body):
        if marker == 0xDB:
            at += 1 + (128 if body[at] >> 4 else 64)
        else:
            at += 17 + sum(body[at + 1:at + 17])
    return at == len(body) and at > 0


def _exact(marker: int, body: bytes) -> bool:
    if marker in {0xC4, 0xDB}:
        return _whole_tables(marker, body)
    if marker == 0xDD:
        return len(body) == 2
    if marker == _SOS:
        return len(body) >= 4 and len(body) == 4 + 2 * body[0]
    return len(body) >= 6 and len(body) == 6 + 3 * body[5]


def _segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def _jpeg(data: bytes) -> tuple[Picture, int]:
    size: tuple[int, int] | None = None
    orientation, scans, kept = 1, 0, bytearray()
    for marker, body, coded in _segments(data):
        if marker == _APP1 and orientation == 1 and body.startswith(_EXIF):
            orientation = _orientation(body[len(_EXIF):])
        elif marker == _APP14 and body.startswith(b"Adobe") and len(body) >= 12:
            kept += _segment(_APP14, body[:12])  # says how the colours are stored
        elif 0xC0 <= marker <= 0xCF and marker not in _JPEG_KEPT:
            raise PictureRefused("PICTURE_FORMAT_NOT_SUPPORTED", 415)
        elif marker in _JPEG_KEPT:
            _damaged(not _exact(marker, body))
            if marker in _FRAMES:
                _damaged(size is not None)
                height, width = struct.unpack_from(">HH", body, 1)
                size = _sized(width, height)
            scans += marker == _SOS
            _damaged(scans > _JPEG_SCANS)
            kept += _segment(marker, body) + coded
    if size is None or not scans:
        raise PictureRefused("PICTURE_DAMAGED")
    return Picture(JPEG, *size, bytes((0xFF, _SOI)) + bytes(kept) + bytes((0xFF, _EOI))), orientation
