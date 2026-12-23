# SPDX-License-Identifier: AGPL-3.0-only
"""``GET /control/integrations``: the External integrations page. Read only, for the control token or a paired browser.

There is no route that writes: who may sign in, who may approve and which scanner program runs are set in files by the
operator, so that a browser session can never widen them (``docs/operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md``).
"""
# No ``from __future__ import annotations``: FastAPI must see the annotation built from the local ``control_auth``.
from collections.abc import Mapping
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import FastAPI

from pados.config import Settings
from pados.enterprise.secrets import service_environment
from pados.external_integrations.catalog import INTEGRATIONS, RUNBOOK
from pados.external_integrations.checks import entries_of
from pados.external_integrations.model import Integration, Label, overall


def _view(settings: Settings, item: Integration, environ: Mapping[str, str]) -> dict[str, Any]:
    entries = entries_of(settings, item.integration_id, environ)
    return {**asdict(item), "live": Label.NOT_LIVE_VALIDATED, "state": overall(entries),
            "entries": [asdict(entry) for entry in entries]}


def integrations_view(settings: Settings, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    active = service_environment() if environ is None else environ
    return {"runbook": RUNBOOK, "integrations": [_view(settings, item, active) for item in INTEGRATIONS]}


def register_external_integration_routes(app: FastAPI, settings: Settings, *, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get("/control/integrations")
    def control_integrations(_: ControlAuth) -> dict[str, Any]:
        return {"status": "ok", **integrations_view(settings)}
