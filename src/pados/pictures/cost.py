# SPDX-License-Identifier: AGPL-3.0-only
"""How many tokens a picture takes: an estimate for the window, and a high ceiling for the spending limit."""
from __future__ import annotations

from collections.abc import Iterable

from pados.pictures.contract import Picture

# Models cut a picture into squares and count each as one token. 28 pixels is the smallest square in common use, and
# some models use a fixed number whatever the size, so a small picture is not counted as nearly nothing.
SQUARE, AT_LEAST = 28, 768
# Text has a proven ceiling (a token is at least one byte). A picture has none: a provider may count it as it likes.
# The highest published rule known when this was written charges about 48,000 for one picture.
MOST_PER_PICTURE = 60_000


def estimate_size(width: int, height: int) -> int:
    return max(AT_LEAST, -(-width // SQUARE) * -(-height // SQUARE))


def estimate_pictures(pictures: Iterable[Picture]) -> int:
    return sum(estimate_size(item.width, item.height) for item in pictures)


def most_picture_tokens(pictures: Iterable[Picture]) -> int:
    return sum(max(MOST_PER_PICTURE, estimate_size(item.width, item.height)) for item in pictures)
