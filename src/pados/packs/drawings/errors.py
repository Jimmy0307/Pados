# SPDX-License-Identifier: AGPL-3.0-only
"""The closed failure codes of this pack. No message ever contains file content."""
from __future__ import annotations

CODES = ("DRAWING_INPUT_INVALID", "DRAWING_TOO_LARGE", "DRAWING_DAMAGED", "DRAWING_TOO_COMPLEX", "DRAWING_FORMAT_NOT_READ")


class DrawingError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
