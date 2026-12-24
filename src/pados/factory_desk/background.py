# SPDX-License-Identifier: AGPL-3.0-only
"""The factory supervisor starts and stops with the server."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from pados.factory_desk.supervisor import FactorySupervisor


def supervise(app: FastAPI, supervisor: FactorySupervisor) -> None:
    """Put the supervisor around the lifespan the app already has: started last, stopped first."""
    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(running: Any) -> AsyncIterator[Any]:
        async with inner(running) as state:
            supervisor.start()
            try:
                yield state
            finally:
                await asyncio.to_thread(supervisor.stop)

    app.router.lifespan_context = lifespan
