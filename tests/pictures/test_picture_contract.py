# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import base64
import hashlib
import struct
import zlib

import pytest

from pados.pictures import contract
from pados.pictures.contract import PictureRefused, prepare, verified
from tests.pictures.picture_samples import PLACE, jpeg, png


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


@pytest.mark.parametrize("order", ["<", ">"])
def test_jpeg_loses_the_place_and_keeps_its_orientation(order: str) -> None:
    found = prepare(jpeg(orientation=6, order=order, tail=b"second picture " + PLACE))
    assert (found.width, found.height) == (8, 6)
    assert PLACE not in found.data and b"JFIF" not in found.data and b"second" not in found.data
    assert contract._orientation(found.data[6:]) == 6
    assert found.data.endswith(b"\x12\xff\x00\x34\xff\xd0\x56\xff\xd9")


def test_a_picture_that_stands_upright_has_no_camera_data() -> None:
    assert b"Exif" not in prepare(jpeg(orientation=1)).data
    assert b"Exif" not in prepare(jpeg(orientation=99)).data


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
