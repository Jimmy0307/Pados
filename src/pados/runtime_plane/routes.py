# SPDX-License-Identifier: AGPL-3.0-only
"""Models, capacity, usage and prices for the Control Center, behind the single ``control_auth`` dependency.

SESSION SCOPES (``src/pados/identity/scopes.py``): a paired browser may read all of it. Entering or removing a price
changes what every later cost says, and starting a server runs a program, so those stay with the control token, and so
does stopping one: a browser that could stop a server could not start it again. Measuring, registering and revoking are
in ``pados.model_measurements``. Authorizing has no route at all; the model list carries the exact command for the terminal.
"""
# No ``from __future__ import annotations``: FastAPI must see the route annotations built from the local
# ``control_auth`` dependency at definition time.
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict
from decimal import Decimal
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from pados.config import Settings
from pados.control.product_errors import ProductControlError, require_uuid
from pados.exclusive_inference import inventory
from pados.logging_config import get_logger
from pados.model_downloads.routes import register_download_routes
from pados.model_measurements.routes import register_measurement_routes
from pados.model_measurements.service import ModelMeasurements
from pados.providers.diagnostics import ProviderDiagnostics
from pados.providers.setup import NATIVE_KIND, SetupError
from pados.runtime_plane import usage
from pados.runtime_plane.capacity import exclusive_session_active, reservation_book
from pados.runtime_plane.lifecycle import LifecycleError, RuntimeLifecycle
from pados.runtime_plane.models import model_rows
from pados.runtime_plane.owner_routes import register_owner_routes
from pados.runtime_plane.picture_features import features, with_sight
from pados.runtime_plane.plan import ModelPlanner
from pados.runtime_plane.reservations import ReservationRefused
from pados.runtime_plane.spending_guard import SpendingGuard
from pados.runtime_plane.vision import VisionBook

_LOG = get_logger("pados.runtime_plane.routes")
Price = Annotated[Decimal, Field(ge=0, le=Decimal(1_000_000), max_digits=14, decimal_places=6)]
SessionScope = Callable[[Settings], AbstractContextManager[Session]]


class PriceEntry(BaseModel):
    """What the owner pays per million tokens. There is no default and PADOS never fills one in."""

    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(min_length=1, max_length=40)
    model_name: str = Field(min_length=1, max_length=200)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    input_per_million: Price
    output_per_million: Price


def capacity_view(settings: Settings) -> dict[str, Any]:
    book = reservation_book(settings)
    now = inventory.resources()
    hidden = {"owner_pid", "owner_created"}
    return {"limits": asdict(book.limits), "exclusive_session": exclusive_session_active(),
            "resources": now.as_dict(),
            "tickets": [{k: v for k, v in asdict(ticket).items() if k not in hidden} for ticket in book.snapshot()]}


def register_runtime_plane_routes(app: FastAPI, settings: Settings, *, control_auth: Any, session_scope: SessionScope,
                                  diagnostics: ProviderDiagnostics) -> None:
    ControlAuth = Annotated[None, control_auth]
    lifecycle = RuntimeLifecycle(settings)
    guard = SpendingGuard(settings, lambda: session_scope(settings))
    diagnostics.spending = guard  # a chat probe of a gateway is a paid call as well
    register_owner_routes(app, settings, control_auth=control_auth, guard=guard, diagnostics=diagnostics)
    register_download_routes(app, settings, control_auth=control_auth)
    measurements = ModelMeasurements(settings, lambda: model_rows(settings, diagnostics.overview()["providers"]))
    register_measurement_routes(app, measurements, control_auth=control_auth)

    sight = VisionBook(settings)

    def seen_models(overview: dict[str, Any]) -> list[dict[str, Any]]:
        entries = [item for item, _ in diagnostics.providers(diagnostics.store.load())]
        return with_sight(model_rows(settings, overview["providers"]), overview["providers"], entries, sight)

    def run(handler: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return {"status": "ok", **handler()}
        except (LifecycleError, SetupError, ProductControlError) as exc:
            raise HTTPException(status_code=exc.status, detail=exc.code) from exc
        except ReservationRefused as exc:
            raise HTTPException(status_code=503, detail=exc.code) from exc

    @app.get("/control/models")
    def control_models(_: ControlAuth) -> object:
        def models() -> dict[str, Any]:
            overview = diagnostics.overview()
            setup = diagnostics.store.load()
            runtimes = {item.provider_id: lifecycle.status(item) for item in setup.providers if item.kind == NATIVE_KIND}
            return {"models": seen_models(overview), "runtimes": runtimes,
                    "catalog": overview["catalog"], "authorizations": overview["authorizations"]}

        return run(models)

    @app.get("/control/picture-features")
    def control_picture_features(_: ControlAuth) -> object:
        def read() -> dict[str, Any]:
            overview = diagnostics.overview()
            return {"features": features(settings, seen_models(overview), overview["providers"],
                                         ModelPlanner(settings).candidates(), sight)}

        return run(read)

    @app.get("/control/model-capacity")
    def control_model_capacity(_: ControlAuth) -> object:
        return run(lambda: capacity_view(settings))

    @app.get("/control/model-usage")
    def control_model_usage(_: ControlAuth, days: Annotated[int, Query(ge=1, le=366)] = 30,
                            project_id: Annotated[str | None, Query(max_length=40)] = None) -> object:
        def read() -> dict[str, Any]:
            project = require_uuid(project_id) if project_id else None
            with session_scope(settings) as session:
                return {"days": days,
                        "by_model": usage.summary(session, group="model", days=days, project_id=project),
                        "by_project": usage.summary(session, group="project", days=days, project_id=project),
                        "recent": usage.recent(session, project_id=project)}

        return run(read)

    @app.get("/control/model-prices")
    def control_model_prices(_: ControlAuth) -> object:
        def read() -> dict[str, Any]:
            with session_scope(settings) as session:
                return {"prices": usage.prices(session)}

        return run(read)

    @app.put("/control/model-prices")
    def control_model_price_set(payload: PriceEntry, _: ControlAuth) -> object:
        def write() -> dict[str, Any]:
            with session_scope(settings) as session:
                usage.set_price(session, **payload.model_dump())
                return {"prices": usage.prices(session)}

        return run(write)

    @app.delete("/control/model-prices")
    def control_model_price_remove(provider_id: Annotated[str, Query(max_length=40)],
                                   model_name: Annotated[str, Query(max_length=200)], _: ControlAuth) -> object:
        def remove() -> dict[str, Any]:
            with session_scope(settings) as session:
                if not usage.remove_price(session, provider_id=provider_id, model_name=model_name):
                    raise ProductControlError("PRICE_NOT_FOUND", 404)
                return {"prices": usage.prices(session)}

        return run(remove)

    @app.post("/control/providers/{provider_id}/start")
    def control_runtime_start(provider_id: str, _: ControlAuth) -> object:
        return run(lambda: {"runtime": lifecycle.start(provider_id)})

    @app.post("/control/providers/{provider_id}/stop")
    def control_runtime_stop(provider_id: str, _: ControlAuth) -> object:
        return run(lambda: {"runtime": lifecycle.stop(provider_id)})
