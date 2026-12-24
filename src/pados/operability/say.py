# SPDX-License-Identifier: AGPL-3.0-only
"""Text for the terminal that never fails on a character.

Output that is redirected uses the character set of the system, such as cp950. Text of somebody else can hold characters
that it lacks, and the command would then break off after its work was done. Such a character is written as its JSON
escape, so a JSON answer stays readable for a program.
"""
from __future__ import annotations

import json
import sys

import typer


def _fits(text: str, encoding: str) -> bool:
    try:
        text.encode(encoding)
    except UnicodeEncodeError:
        return False
    return True


def say(text: str) -> None:
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    typer.echo(text if _fits(text, encoding) else "".join(ch if _fits(ch, encoding) else json.dumps(ch)[1:-1] for ch in text))
