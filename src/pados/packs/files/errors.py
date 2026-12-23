# SPDX-License-Identifier: AGPL-3.0-only
"""The closed failure codes of this pack. No message ever contains file content."""
from __future__ import annotations

CODES = ("FILES_INPUT_INVALID", "FILES_INPUT_TOO_LARGE", "FILES_OUTPUT_TOO_LARGE", "OFFICE_FORMAT_UNSUPPORTED",
         "OFFICE_FILE_DAMAGED", "OFFICE_XML_REFUSED", "TABLE_ENCODING_UNSUPPORTED", "CODE_NOT_PARSEABLE", "DIFF_MALFORMED")


class ReadError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
