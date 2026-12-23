# SPDX-License-Identifier: AGPL-3.0-only
"""Which characters of a stranger's text a person can see."""
from __future__ import annotations

import unicodedata


def visible(character: str) -> bool:
    """False for controls, direction marks, zero-width and tag characters, line separators and unassigned code points."""
    return character.isprintable() or unicodedata.category(character) == "Zs"
