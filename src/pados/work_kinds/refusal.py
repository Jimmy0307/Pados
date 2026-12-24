# SPDX-License-Identifier: AGPL-3.0-only
"""Why an input of a step is refused."""
from __future__ import annotations


class InputRefused(ValueError):
    """``code`` is closed; ``detail`` names the field, document or picture it is about."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail
