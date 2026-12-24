# SPDX-License-Identifier: AGPL-3.0-only
"""Text of a plan or an agent as a person sees it before deciding.

A character that draws nothing, or that reorders what stands beside it, is written as its escape: the person sees that it
is there. Nothing is removed or replaced, because the worker gets the text unchanged. The rule is the one that PADOS uses
for every text of a stranger (``pados.extensions.text``).
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import PurePath

from pados.execution.context import REDACTED_MARKER, redact
from pados.extensions.text import visible
from pados.release.secret_scan import scan_text


def hide_keys(text: str) -> str:
    """The one rule for text of a run that a person or an agent sees: both scanners of PADOS, the one for prompts and the
    one that a push is searched with. Text that either of them finds something in is withheld as a whole."""
    return REDACTED_MARKER if scan_text("run", text) else redact(text)


def escaped(text: str, *, keep: str = "\n") -> str:
    """``text`` with every invisible character as its JSON escape. The characters in ``keep`` stay."""
    return "".join(ch if ch in keep or visible(ch) else json.dumps(ch)[1:-1] for ch in text)


_SLASH = r"(?:[\\/]|%5C|%2F)"


def _spelled(char: str) -> str:
    """A pattern for ``char`` as it is and as a URI writes it."""
    return f"(?:{re.escape(char)}|{''.join(f'%{byte:02X}' for byte in char.encode('utf-8', 'surrogatepass'))})"


def without_places(text: str, places: Mapping[PurePath, str]) -> str:
    """``text`` with folders of this computer named by a word, in either kind of slash, as an escaped string and as a URI.
    The folder's name often holds the person's account name."""
    for place, word in places.items():
        parts = ["".join(map(_spelled, part)) for part in re.split(r"[\\/]+", str(place)) if part]
        lead = _SLASH if str(place).startswith("/") else ""
        text = re.sub(lead + f"(?:{_SLASH})+".join(parts), lambda _found, name=word: name, text, flags=re.IGNORECASE)  # type: ignore[misc]
    return text
