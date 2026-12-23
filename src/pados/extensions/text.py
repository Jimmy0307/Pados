# SPDX-License-Identifier: AGPL-3.0-only
"""Which characters of a stranger's text a person can see."""
from __future__ import annotations

import unicodedata

# Letters, marks and symbols by category, but they draw nothing: joiners, fillers, variation selectors, the empty braille
# cell. A run of variation selectors can carry a whole hidden sentence to a model. An emoji with FE0F is refused as well.
_DRAWS_NOTHING = frozenset({0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, *range(0x180B, 0x1810),
                            *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)})


def visible(character: str) -> bool:
    """False for controls, direction marks, zero-width and tag characters, line separators, unassigned code points and
    the characters above."""
    if ord(character) in _DRAWS_NOTHING:
        return False
    return character.isprintable() or unicodedata.category(character) == "Zs"
