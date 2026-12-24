# SPDX-License-Identifier: AGPL-3.0-only
"""``/control/model-measurements`` and revoking an authorization, behind the single ``control_auth`` dependency.

SESSION SCOPES: a paired browser may read how a measurement goes. Every change needs the control token, because a
measurement holds the GPU for minutes, registering decides what PADOS holds as measured, and a browser that revoked an
authorization could not give it back. There is no route that authorizes.
"""
# No ``from __future__ import annotations``: FastAPI must see the route annotations built from the local
# ``control_auth`` dependency at definition time.
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from pados.model_measurements.service import MeasurementRefused, ModelMeasurements

ROOT = "/control/model-measurements"


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MeasurementStart(_Body):
    """A model that PADOS found, by name. The address comes from the owner's provider entry."""

    provider_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,39}$")
    model: str = Field(min_length=1, max_length=200)


class RegistrationStart(_Body):
    profile_id: str = Field(pattern=r"^mcp-[0-9a-f]{8,64}$")
    # The earlier permission the person was shown and confirmed (``earlier_permission_id``): none, all projects, or
    # the digest of exactly the projects in which this model may be used again.
    confirmed_permission: str = Field(default="0", pattern=r"^(0|ALL|[0-9a-f]{16})$")


class Revocation(_Body):
    model_ref: str = Field(min_length=3, max_length=400)


def register_measurement_routes(app: FastAPI, desk: ModelMeasurements, *, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    def run(handler: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return {"status": "ok", **handler()}
        except MeasurementRefused as exc:
            raise HTTPException(status_code=exc.status, detail=exc.code) from None

    @app.get(ROOT)
    def model_measurement(_: ControlAuth) -> object:
        return run(lambda: {"measurement": desk.last(), "unfinished_folders": desk.unfinished()})

    @app.post(ROOT)
    def model_measurement_start(payload: MeasurementStart, _: ControlAuth) -> object:
        return run(lambda: {"measurement": desk.start(payload.provider_id, payload.model)})

    @app.post(ROOT + "/cancel")
    def model_measurement_cancel(_: ControlAuth) -> object:
        return run(lambda: {"measurement": desk.cancel()})

    @app.post(ROOT + "/register")
    def model_measurement_register(payload: RegistrationStart, _: ControlAuth) -> object:
        return run(lambda: {"registered": desk.register(payload.profile_id, payload.confirmed_permission)})

    @app.post("/control/models/revoke")
    def model_authorization_revoke(payload: Revocation, _: ControlAuth) -> object:
        return run(lambda: {"revoked": desk.revoke(payload.model_ref)})
