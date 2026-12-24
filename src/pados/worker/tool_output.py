# SPDX-License-Identifier: AGPL-3.0-only
"""The output of a tool as text. Tools write UTF-8 or the code page of the computer (cp950 on a Traditional Chinese
Windows). ``subprocess`` with ``text=True`` expects only one of them and loses the whole output at the first other byte."""
from __future__ import annotations

import locale


def as_text(output: bytes | str | None) -> str:
    """UTF-8 when every byte fits, else the code page of the computer. A byte that fits neither becomes a mark."""
    if output is None:
        return ""
    if isinstance(output, str):
        return output.replace("\r\n", "\n")
    try:
        text = output.decode("utf-8")
    except UnicodeDecodeError:
        text = output.decode(locale.getpreferredencoding(False), errors="replace")
    return text.replace("\r\n", "\n")
