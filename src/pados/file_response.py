# SPDX-License-Identifier: AGPL-3.0-only
"""One way to send a user's file to the browser: as a download that the browser must not run, guess or keep.

Always an attachment. Only the viewer in the Control Center, which has its own rules for each type, shows a file in a page.
"""
from __future__ import annotations

import re
from typing import Final
from urllib.parse import quote

from fastapi import Response

_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
FILE_HEADERS: Final = {
    "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "sandbox; default-src 'none'", "Cross-Origin-Resource-Policy": "same-origin",
}


def file_response(name: str, media_type: str, sha256: str, data: bytes) -> Response:
    plain = _UNSAFE_NAME.sub("_", name) or "file"
    return Response(content=data, media_type=media_type, headers={
        **FILE_HEADERS, "X-PADOS-SHA256": sha256,
        "Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"})
