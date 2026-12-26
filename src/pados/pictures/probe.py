# SPDX-License-Identifier: AGPL-3.0-only
"""A picture made here with four random digits: a model that names them has looked at it.

The digits are drawn anew for each check, so a model without sight has one chance in ten thousand. A pass shows that
pictures arrive and are looked at. It says nothing about how well the model reads a photograph or a scan.
"""
from __future__ import annotations

import re
import secrets
import struct
import zlib

from pados.pictures.contract import Picture, png_chunk, prepare

QUESTION = "The picture shows four digits. Write only these four digits, nothing else."
LENGTH = 4
_SCALE, _MARGIN = 14, 3
_FONT = {  # five by seven; the zero has no stroke inside, which a small model that sees well read as a nine
    "0": "01110 10001 10001 10001 10001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100"}


def new_digits() -> str:
    return "".join(secrets.choice("0123456789") for _ in range(LENGTH))


def draw(digits: str) -> Picture:
    blank = "0" * _MARGIN
    lines = [blank + "00".join(_FONT[digit].split()[row] for digit in digits) + blank for row in range(7)]
    empty = "0" * len(lines[0])
    rows = [*[empty] * _MARGIN, *lines, *[empty] * _MARGIN]
    pixels = b"".join((b"\x00" + b"".join((b"\x00" if dot == "1" else b"\xff") * _SCALE for dot in row)) * _SCALE
                      for row in rows)
    head = struct.pack(">IIBBBBB", len(empty) * _SCALE, len(rows) * _SCALE, 8, 0, 0, 0, 0)
    return prepare(b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", head) + png_chunk(b"IDAT", zlib.compress(pixels))
                   + png_chunk(b"IEND", b""))


def passed(answer: str, digits: str) -> bool:
    """The four digits and no others; spaces or a sentence around them do not matter."""
    return "".join(re.findall(r"[0-9]", answer)) == digits
