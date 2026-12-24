# SPDX-License-Identifier: AGPL-3.0-only
"""A record that a reader made of a file, for tools that need more than its text: plain JSON values inside fixed limits.

The reader parsed hostile input, so the server checks the record before it stores it. What the values mean is only known to
the pack that wrote them and the tool that reads them.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

MAX_DEPTH, MAX_VALUES = 8, 3_000_000


def checked_record(value: Any, text: Callable[[str], str] = str) -> dict[str, Any]:
    """The record with ``text`` applied to every string; ValueError when it is not one."""
    left = MAX_VALUES

    def checked(item: Any, depth: int) -> Any:
        nonlocal left
        left -= 1
        if left < 0 or depth > MAX_DEPTH:
            raise ValueError("RECORD_TOO_LARGE")
        if item is None or isinstance(item, bool | int):
            return item
        if isinstance(item, str):
            return text(item)
        if isinstance(item, float) and math.isfinite(item):
            return item
        if isinstance(item, list):
            return [checked(one, depth + 1) for one in item]
        if isinstance(item, dict) and all(isinstance(key, str) for key in item):
            return {text(key): checked(one, depth + 1) for key, one in item.items()}
        raise ValueError("RECORD_INVALID")

    if not isinstance(value, dict):
        raise ValueError("RECORD_INVALID")
    found: dict[str, Any] = checked(value, 0)
    return found
