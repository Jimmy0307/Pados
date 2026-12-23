# SPDX-License-Identifier: AGPL-3.0-only
"""The step driver starts and stops with the server, and says what it does."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext

from fastapi import FastAPI

from pados.project_knowledge.background import Lifespan
from pados.step_driver.driver import StepDriver


def step_driver_lifespan(driver: StepDriver, inner: Lifespan | None) -> Lifespan:
    """Outermost, so the driver is stopped before the services its steps use."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with inner(app) if inner is not None else nullcontext():
            driver.start()
            try:
                yield
            finally:
                await asyncio.to_thread(driver.stop)

    return lifespan
