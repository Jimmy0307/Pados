# SPDX-License-Identifier: AGPL-3.0-only
"""The spending limits and Exclusive Inference Mode for the Control Center, behind the single ``control_auth``.

SESSION SCOPES (``src/pados/identity/scopes.py``): a paired browser may read both. Setting or removing a limit decides
how much money may be spent, so it stays with the control token. Exclusive mode has no route that starts, stops or
restores anything, with any credential: it pauses programs and runs one, which only the person at the terminal sees.
"""
# No ``from __future__ import annotations``: FastAPI must see the route annotations built from the local
# ``control_auth`` dependency at definition time.
from collections.abc import Callable
from decimal import Decimal
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from pados.config import Settings
from pados.exclusive_inference.view import Preflight, status_view
from pados.providers.diagnostics import ProviderDiagnostics
from pados.providers.setup import GATEWAY_KIND, SetupError
from pados.runtime_plane.capacity import measurement_running
from pados.runtime_plane.spending import Limit, SpendingRefused, view
from pados.runtime_plane.spending_guard import PRICE_UNREADABLE, SpendingGuard

ACTOR = "control-token"


class LimitEntry(BaseModel):
    """The most a provider may cost in one calendar month (UTC). Zero stops every call to it."""

    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(min_length=1, max_length=40)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    amount: Annotated[Decimal, Field(ge=0, le=Decimal(1_000_000_000), max_digits=16, decimal_places=6)]


def register_owner_routes(app: FastAPI, settings: Settings, *, control_auth: Any, guard: SpendingGuard,
                          diagnostics: ProviderDiagnostics) -> None:
    ControlAuth = Annotated[None, control_auth]
    preflight = Preflight(lambda: measurement_running(settings))

    def run(handler: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return {"status": "ok", **handler()}
        except SetupError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.code) from exc
        except SpendingRefused as exc:
            raise HTTPException(status_code=503, detail=exc.code) from exc
        except SQLAlchemyError as exc:
            raise HTTPException(status_code=503, detail=PRICE_UNREADABLE) from exc

    def spending() -> dict[str, Any]:
        month = guard.ledger.month()
        gateways = [{"provider_id": item.provider_id, "name": item.display_name or item.provider_id}
                    for item in diagnostics.store.load().providers if item.kind == GATEWAY_KIND]
        return {"month": month, "providers": gateways, "spending": view(guard.ledger.read(), month)}

    @app.get("/control/spending-limits")
    def control_spending(_: ControlAuth) -> object:
        return run(spending)

    @app.put("/control/spending-limits")
    def control_spending_set(payload: LimitEntry, _: ControlAuth) -> object:
        def write() -> dict[str, Any]:
            item = diagnostics.store.load().get(payload.provider_id)
            if item is None or item.kind != GATEWAY_KIND:
                raise SetupError("SPENDING_LIMIT_ONLY_FOR_GATEWAYS", 404 if item is None else 422)
            guard.set_limit(payload.provider_id, Limit(payload.currency, payload.amount), actor=ACTOR)
            return spending()

        return run(write)

    @app.delete("/control/spending-limits")
    def control_spending_remove(provider_id: Annotated[str, Query(max_length=40)], _: ControlAuth) -> object:
        def remove() -> dict[str, Any]:
            if not guard.remove_limit(provider_id, actor=ACTOR):
                raise SetupError("SPENDING_LIMIT_NOT_FOUND", 404)
            return spending()

        return run(remove)

    @app.get("/control/exclusive-inference")
    def control_exclusive(_: ControlAuth) -> object:
        return run(status_view)

    @app.get("/control/exclusive-inference/preflight")
    def control_exclusive_preflight(_: ControlAuth) -> object:
        return run(preflight.view)
