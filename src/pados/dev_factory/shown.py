# SPDX-License-Identifier: AGPL-3.0-only
"""Text of a plan or an agent as a person sees it before deciding.

A character that draws nothing, or that reorders what stands beside it, is written as its escape: the person sees that it
is there. Nothing is removed or replaced, because the worker gets the text unchanged. The rule is the one that PADOS uses
for every text of a stranger (``pados.extensions.text``).
"""
from __future__ import annotations

import json

from pados.extensions.text import visible


def escaped(text: str, *, keep: str = "\n") -> str:
    """``text`` with every invisible character as its JSON escape. The characters in ``keep`` stay."""
    return "".join(ch if ch in keep or visible(ch) else json.dumps(ch)[1:-1] for ch in text)
