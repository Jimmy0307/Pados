# SPDX-License-Identifier: AGPL-3.0-only
"""Which references in an answer point to something the model was really given.

GIVEN means only that: the source was in the prompt. Whether it supports the sentence is for the reader to judge.
Everything else an answer refers to, an unknown number, a file it was not shown or a web address, is UNVERIFIED.
"""
from __future__ import annotations

import re
from typing import Any

GIVEN, UNVERIFIED = "GIVEN", "UNVERIFIED"
MAX_CITATIONS = 50
_BRACKETS = re.compile(r"[\[\u3010]([^\[\]\u3010\u3011\n]{1,200})[\]\u3011]")
_LABEL = re.compile(r"^(?:source\s*)?S?(\d{1,4})$", re.IGNORECASE)
_LABELS = re.compile(r"^\s*(?:source\s*)?S\d{1,4}(?:\s*[,;\u3001\uff0c]\s*(?:source\s*)?S?\d{1,4})*\s*$", re.IGNORECASE)
_FILE = re.compile(r"^[\w./ -]+\.(?:md|txt|pdf|docx?|html?)$", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s<>\"')\]]{3,300}")


def _references(answer: str) -> list[str]:
    found: list[str] = []
    for match in _BRACKETS.finditer(answer):
        inner = match.group(1).strip()
        if _LABELS.match(inner):
            found += [f"S{int(m.group(1))}" for part in re.split(r"[,;\u3001\uff0c]", inner)
                      if (m := _LABEL.match(part.strip()))]
        elif _FILE.match(inner):
            found.append(inner)
    return [*found, *_URL.findall(answer)]


def resolve(answer: str, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every distinct reference in order, with the source it resolves to or UNVERIFIED."""
    by_label = {item["id"]: item for item in sources}
    by_document = {item["document"]: item for item in reversed(sources)}
    rows = []
    for reference in list(dict.fromkeys(_references(answer)))[:MAX_CITATIONS]:
        source = by_label.get(reference) or by_document.get(reference)
        rows.append({"reference": reference, "status": GIVEN if source else UNVERIFIED,
                     "source": source["id"] if source else None})
    return rows
