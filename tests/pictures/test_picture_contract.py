# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import base64
import hashlib
import struct
import time
import zlib

import pytest

from pados.pictures import contract
from pados.pictures.contract import PictureRefused, prepare, verified
from tests.pictures.picture_samples import PLACE, camera_data, coded_png, jpeg, png, segment


def code(data: bytes) -> str:
    with pytest.raises(PictureRefused) as refused:
        prepare(data)
    return refused.value.code


def test_the_type_is_the_content() -> None:
    assert prepare(png()).media_type == "image/png"
    assert prepare(jpeg()).media_type == "image/jpeg"
    for other in (b"GIF89a....", b"<svg onload=alert(1)>", b"%PDF-1.7", b"RIFF1234WEBP", b"MZ\x90"):
        assert code(other) == "PICTURE_FORMAT_NOT_SUPPORTED"
    assert code(b"") == "PICTURE_EMPTY"


def test_png_keeps_only_what_shows_it() -> None:
    found = prepare(png(8, 6, (b"tEXt", b"Comment\0" + PLACE), (b"eXIf", PLACE), (b"iTXt", PLACE), tail=PLACE))
    assert (found.width, found.height) == (8, 6)
    assert PLACE not in found.data
    assert found.data == png()


def test_jpeg_loses_the_place_and_everything_behind_the_picture() -> None:
    found = prepare(jpeg(tail=b"second picture " + PLACE))
    assert (found.width, found.height) == (8, 6)
    assert PLACE not in found.data and b"JFIF" not in found.data and b"second" not in found.data
    assert b"Exif" not in found.data and b"Exif" not in prepare(jpeg(orientation=99)).data
    assert found.data.endswith(b"\x12\xff\x00\x34\xff\xd0\x56\xff\xd9")


@pytest.mark.parametrize("order", ["<", ">"])
@pytest.mark.parametrize("turn", range(2, 9))
def test_a_picture_that_a_viewer_would_turn_never_goes_on(order: str, turn: int) -> None:
    """Browsers follow the tag and model runtimes do not: the model would see something else than the person."""
    assert code(jpeg(orientation=turn, order=order)) == contract.TURNED
    assert code(png(8, 6, (b"eXIf", camera_data(turn, order)[6:]))) == contract.TURNED
    second = jpeg(orientation=1)[:-2]
    assert code(b"\xff\xd8" + segment(0xE1, camera_data(1)) + segment(0xE1, camera_data(turn, order)) + second[2:]
                + b"\xff\xd9") == contract.TURNED


def test_the_page_gets_a_copy_to_turn_that_has_only_the_orientation() -> None:
    for data in (jpeg(orientation=6), png(8, 6, (b"eXIf", camera_data(6)[6:]), (b"tEXt", PLACE))):
        shown = contract.to_turn(data)
        assert PLACE not in shown.data and code(shown.data) == contract.TURNED
        assert contract.to_turn(shown.data) == shown
    assert contract.to_turn(jpeg()) == prepare(jpeg())


def test_preparing_twice_changes_nothing() -> None:
    for data in (png(), jpeg(), jpeg(frame=0xC2)):
        once = prepare(data)
        assert prepare(once.data) == once
        assert verified(once.data, once.sha256) == once


def test_a_stored_picture_is_checked_again() -> None:
    found = prepare(png())
    with pytest.raises(PictureRefused, match="PICTURE_CHANGED"):
        verified(found.data + b"x", found.sha256)
    raw = png(8, 6, (b"tEXt", PLACE))
    with pytest.raises(PictureRefused, match="PICTURE_CHANGED"):
        verified(raw, hashlib.sha256(raw).hexdigest())


def test_limits() -> None:
    assert code(b"\x89PNG\r\n\x1a\n" + b"0" * contract.MAX_BYTES) == "PICTURE_TOO_LARGE"
    big = bytearray(png())
    big[16:24] = struct.pack(">II", 6000, 6000)
    big[29:33] = struct.pack(">I", zlib.crc32(bytes(big[12:29])))
    assert code(bytes(big)) == "PICTURE_TOO_MANY_PIXELS"
    assert code(jpeg(60_000, 2)) == "PICTURE_TOO_MANY_PIXELS"


@pytest.mark.parametrize("data", [
    png()[:-20], png()[:40], png(0, 6), jpeg()[:-2], jpeg()[:30], b"\xff\xd8\xff", b"\xff\xd8\xff\xe0\x00\x01",
    b"\x89PNG\r\n\x1a\n", png().replace(b"IDAT", b"IDAX"), jpeg(0, 5),
    b"\xff\xd8\xff\xda\x00\x02\x11\xff\xd9",
])
def test_damaged_files_are_refused(data: bytes) -> None:
    assert code(data) == "PICTURE_DAMAGED"


HIDDEN = b"SECRET " + PLACE
ROWS = zlib.compress(b"\0" * 110)  # 10 x 10 grey


@pytest.mark.parametrize("data", [
    coded_png(10, 10, 8, 0, ROWS + HIDDEN),
    coded_png(10, 10, 8, 0, zlib.compress(b"\0" * 110 + HIDDEN)),
    coded_png(10, 10, 8, 0, zlib.compress(b"\0" * 109)),
    coded_png(10, 10, 8, 0, ROWS[:-3]),
    coded_png(10, 10, 8, 3, ROWS, (b"PLTE", b"\0" * 4)),
    coded_png(10, 10, 1, 3, zlib.compress(b"\0" * 30), (b"PLTE", b"\0" * 9)),
    coded_png(10, 10, 8, 3, ROWS, (b"PLTE", b"\0" * 3), (b"PLTE", b"\0" * 3)),
    coded_png(10, 10, 8, 3, ROWS, (b"PLTE", b"\0" * 3), (b"tRNS", b"\0" * 2)),
    coded_png(10, 10, 8, 0, ROWS, (b"tRNS", HIDDEN)),
    png()[:-12] + contract.png_chunk(b"IEND", HIDDEN),
    jpeg().replace(segment(0xDB, b"\0" * 65), segment(0xDB, b"\0" * 65 + HIDDEN)),
    jpeg().replace(segment(0xC4, b"\0\1" + b"\0" * 16), segment(0xC4, b"\0\1" + b"\0" * 16 + HIDDEN)),
    jpeg().replace(segment(0xDA, b"\x01\x01\x00\x00\x3f\x00"), segment(0xDA, b"\x01\x01\x00\x00\x3f\x00" + HIDDEN)),
])
def test_bytes_that_belong_to_no_picture_are_refused(data: bytes) -> None:
    assert code(data) == "PICTURE_DAMAGED"


def test_a_palette_that_nothing_needs_is_dropped() -> None:
    assert b"PLTE" not in prepare(coded_png(10, 10, 8, 0, ROWS, (b"PLTE", b"\0" * 3))).data
    assert b"PLTE" in prepare(coded_png(10, 10, 8, 3, ROWS, (b"PLTE", b"\0" * 3), (b"tRNS", b"\0"))).data


@pytest.mark.parametrize(("width", "height"), [(1, 1), (3, 5), (8, 8), (10, 10)])
def test_an_interlaced_picture_has_its_own_size(width: int, height: int) -> None:
    passes = [((width - x + dx - 1) // dx, (height - y + dy - 1) // dy) for x, y, dx, dy in contract._ADAM7]
    size = sum(rows * (1 + columns * 3) for columns, rows in passes if columns > 0 and rows > 0)
    assert prepare(coded_png(width, height, 8, 2, zlib.compress(b"\0" * size), interlace=1)).width == width
    assert code(coded_png(width, height, 8, 2, zlib.compress(b"\0" * (size + 1)), interlace=1)) == "PICTURE_DAMAGED"


def test_files_made_to_be_slow_are_answered_quickly() -> None:
    room = contract.MAX_BYTES - 2000
    head, scan = jpeg()[:-9], segment(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\1"
    empty = contract.png_chunk(b"IDAT", b"")
    slow = [png()[:33] + empty * (room // 12) + png()[33:], head + b"\xff" * room + b"\xd9",
            b"\xff\xd8" + b"\xff" * room + jpeg()[3:], head + scan * (room // len(scan)) + b"\xff\xd9",
            b"\xff\xd8" + segment(0xFE, b"") * (room // 4) + jpeg()[2:]]
    for data in slow:
        started = time.process_time()
        try:
            assert len(prepare(data).data) < 1000
        except PictureRefused as refused:
            assert refused.code == "PICTURE_DAMAGED"
        assert time.process_time() - started < 1


def test_unusual_jpeg_codings_are_refused() -> None:
    assert code(jpeg(frame=0xC9)) == "PICTURE_FORMAT_NOT_SUPPORTED"


def test_every_cut_of_a_file_is_answered() -> None:
    for whole in (png(), jpeg()):
        for end in range(len(whole) - 1):
            with pytest.raises(PictureRefused):
                prepare(whole[:end])


def test_forms_for_the_runtimes_and_no_bytes_in_a_log() -> None:
    found = prepare(png())
    assert base64.b64decode(found.base64) == found.data
    assert found.data_uri.startswith("data:image/png;base64,iVBOR")
    assert "data" not in repr(found)
