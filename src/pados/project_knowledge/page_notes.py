# SPDX-License-Identifier: AGPL-3.0-only
"""What an import says about pages: ``CODE:count:pages``, for example ``NO_TEXT_ON_PAGES:3:3,7-8``.

They are warnings like the others, stored with the version and the import. A page without text can simply be empty, so the
first one is a fact and no failure. The second one is a likely reason, and is said only where the reader of the page saw it."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

NO_TEXT: Final = "NO_TEXT_ON_PAGES"
FONTS_MISSING: Final = "PAGE_FONTS_MISSING"
_ABOUT_PAGES: Final = frozenset({NO_TEXT, FONTS_MISSING, "PAGES_WITHOUT_TEXT"})  # the last one: a count, until December 2026
MAX_RANGES: Final = 50


def page_note(code: str, pages: Sequence[int]) -> tuple[str, ...]:
    """``pages`` in ascending order; nothing to say when there are none."""
    ranges: list[tuple[int, int]] = []
    for page in pages:
        if ranges and page == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], page)
        else:
            ranges.append((page, page))
    named = [str(first) if first == last else f"{first}-{last}" for first, last in ranges[:MAX_RANGES]]
    return (f"{code}:{len(pages)}:{','.join([*named, '…'] if len(ranges) > MAX_RANGES else named)}",) if pages else ()


def about_pages(warnings: Iterable[object]) -> list[str]:
    return [str(warning) for warning in warnings if str(warning).partition(":")[0] in _ABOUT_PAGES]
