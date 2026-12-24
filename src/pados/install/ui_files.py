# SPDX-License-Identifier: AGPL-3.0-only
"""The prebuilt pages, never inside a frame: another page could lay itself over "Accept with my key" (clickjacking)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

FRAME_HEADERS: Final[Mapping[str, str]] = {"Content-Security-Policy": "frame-ancestors 'none'", "X-Frame-Options": "DENY"}


class UiFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers.update(FRAME_HEADERS)
        return response


class ConsoleFiles(UiFiles):
    """Only the Remote console: the Control Center's own pages are not offered on its listener."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        if ".htm" in path.lower() and path != "remote.html":
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)
