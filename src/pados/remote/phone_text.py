# SPDX-License-Identifier: AGPL-3.0-only
"""Words that a person typed on the phone, made safe to show at the home computer.

Control characters and invisible format characters (also the ones that turn the reading direction) go; the words stay.
"""
from __future__ import annotations

import unicodedata

# Letters that show nothing, although Unicode does not call them format characters: Hangul fillers, the empty Braille cell,
# the joiner of combining marks, Khmer and Mongolian signs without a form, and the variation selectors.
_INVISIBLE = frozenset(map(chr, [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, *range(0x180B, 0x1810),
                                 *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)]))
_REFUSED = frozenset({"Cs"})  # half of a character: it can not be stored


class PhoneTextRefused(ValueError):
    """The words hold a NUL or a broken character."""


def _shows(char: str) -> bool:
    return char not in _INVISIBLE and unicodedata.category(char) not in {"Cc", "Cf", "Cs"}


def clean(value: str) -> str:
    """Several lines are allowed. A NUL or half a character is refused, not removed: the words are damaged."""
    if "\x00" in value or any(unicodedata.category(char) in _REFUSED for char in value):
        raise PhoneTextRefused("HUMAN_MESSAGE_INVALID")
    lines = value.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n")
    return "".join(char for char in lines if char in "\n\t" or _shows(char))


def one_line(value: str, limit: int = 300) -> str:
    """The words as a title: one line, also for a row that was stored before the words were cleaned."""
    kept = "".join(char for char in value if char in "\n\r\t" or _shows(char))
    return " ".join(kept.split())[:limit]


def quote(value: str) -> str:
    """Every line marked, so that no line of it can pass for a line of PADOS."""
    return "\n".join(f"> {line}" for line in value.splitlines())
