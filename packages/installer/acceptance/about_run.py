# SPDX-License-Identifier: AGPL-3.0-only
"""What a run was, so that the evidence alone shows it: when it began, and what its folders are like. The path itself is not written,
because it can name a person."""
from __future__ import annotations

import datetime as dt
import unicodedata
from pathlib import Path
from typing import Any

import psutil


def kinds_of_letters(text: str) -> list[str]:
    """Such as ``["CJK", "LATIN", "blank"]``: the first word of the Unicode name of every letter."""
    found = {"blank" if letter.isspace() else unicodedata.name(letter, "UNKNOWN").split()[0] for letter in text if letter.isalpha() or letter.isspace()}
    return sorted(found)


def folder(path: Path) -> dict[str, Any]:
    return {"characters": len(str(path)), "letters": kinds_of_letters(str(path))}


def began() -> str:
    """When Windows started this program, in UTC with milliseconds: three runs can be compared by it."""
    return dt.datetime.fromtimestamp(psutil.Process().create_time(), dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
