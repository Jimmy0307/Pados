# SPDX-License-Identifier: AGPL-3.0-only
"""``/control/providers``: the Control Center's AI provider list, setup and diagnostics (behind ``control_auth``).

Reads show configured providers with two separate levels (reachable vs authorized and measured); diagnostics probe
health, discovery and model identity through the existing paths; writes change only the owner's provider setup file
(non-secret settings and the enabled flag), which can only narrow. None of these routes authorizes a model, routes
work or accepts a result, and no response ever carries a key value (only the NAME of its environment variable).

SESSION SCOPES (as enforced by ``src/pados/identity/scopes.py``; least privilege):
  GET  /control/providers, GET /control/providers/{provider_id}  -> allowed for sessions (read only)
  POST /control/providers/{provider_id}/diagnostics              -> allowed for sessions (observes; writes only
                                                                     content-free attempt receipts; outbound
                                                                     budget per provider and process-wide, 429
                                                                     PROVIDER_DIAGNOSTICS_RATE_LIMITED past it)
  POST /control/providers/{provider_id}/disable                  -> allowed for sessions (only narrows)
  PUT  /control/providers/{provider_id}, POST .../enable         -> control token only (an endpoint or contract edit,
                                                                     or lifting a restriction the operator set)
  POST /control/provider-templates/openai-compatible             -> control token only (names a new address on the
                                                                     internet and the key that is sent to it)
  DELETE /control/providers/{provider_id}                        -> control token only (destroys configuration); refused
                                                                     with PROVIDER_IN_USE while an authorization, a
                                                                     running call or a server PADOS started needs it
"""
# No ``from __future__ import annotations``: FastAPI must see the route annotations built from the local
# ``control_auth`` dependency at definition time.
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.logging_config import get_logger
from pados.providers.diagnostics import DETECTED_ID, ProviderDiagnostics
from pados.providers.gateway_template import OutputField, PublicApi, create
from pados.providers.setup import (
    ProviderKind,
    Requirement,
    ResourceLimits,
    SetupError,
    parse_settings,
    remove,
    set_enabled,
    upsert,
)

from pados.runtime_plane.provider_uses import provider_uses

_LOG = get_logger("pados.providers.routes")


class ProviderUpdate(BaseModel):
    """The whole non-secret setting set of one provider (replace semantics), guarded by the setup revision."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    kind: ProviderKind
    display_name: str = Field(default="", max_length=80)
    endpoint: str | None = Field(default=None, max_length=200)
    contract_path: str | None = Field(default=None, max_length=400)
    timeout_seconds: int = Field(default=30, ge=1, le=600)
    context_window: int | None = Field(default=None, ge=256, le=2_000_000)
    capability_requirement: Requirement | None = None
    project_ids: list[str] = Field(default_factory=list, max_length=64)
    max_classification: DataClassification = DataClassification.PUBLIC
    limits: ResourceLimits = Field(default_factory=ResourceLimits)
    auth_env: str | None = Field(default=None, max_length=64)
    artifact_root: str | None = Field(default=None, max_length=400)
    projector: str | None = Field(default=None, max_length=400)
    image_model: str | None = Field(default=None, max_length=160)


class RevisionGuard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)


class CloudApi(BaseModel):
    """An OpenAI-compatible public API. ``auth_env`` is the NAME of the environment variable with the key; its form is
    checked by the handler, so that a key typed there by mistake is not repeated in a validation message."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    provider_id: str = Field(max_length=40)
    display_name: str = Field(default="", max_length=80)
    base_url: str = Field(max_length=2000)
    auth_env: str = Field(max_length=2000)
    context_tokens: int = Field(ge=1024, le=2_000_000)
    max_output_tokens: int = Field(default=1024, ge=1, le=32_768)
    output_field: OutputField = "max_tokens"
    send_temperature: bool = True
    max_classification: DataClassification = DataClassification.PUBLIC
    project_ids: list[str] = Field(default_factory=list, max_length=64)
    timeout_seconds: int = Field(default=60, ge=5, le=600)


class DiagnosticsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    probe_chat: bool = False
    model: str | None = Field(default=None, min_length=1, max_length=160)


def register_provider_routes(app: FastAPI, settings: Settings, *, control_auth: Any,
                             diagnostics: ProviderDiagnostics | None = None) -> ProviderDiagnostics:
    ControlAuth = Annotated[None, control_auth]
    service = diagnostics or ProviderDiagnostics(settings)

    def run(handler: Callable[[], Any]) -> Any:
        try:
            return handler()
        except SetupError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.code) from exc

    def one(provider_id: str) -> dict[str, Any]:
        overview = service.overview()
        found = next((item for item in overview["providers"] if item["provider_id"] == provider_id), None)
        if found is None:
            raise SetupError("PROVIDER_NOT_CONFIGURED", 404)
        return dict(found)

    @app.get("/control/providers")
    def control_providers(_: ControlAuth) -> object:
        return run(lambda: {"status": "ok", **service.overview()})

    @app.get("/control/providers/{provider_id}")
    def control_provider(provider_id: str, _: ControlAuth) -> object:
        return run(lambda: {"status": "ok", "provider": one(provider_id)})

    @app.post("/control/provider-templates/openai-compatible")
    def control_provider_template(payload: CloudApi, _: ControlAuth) -> object:
        def _create() -> dict[str, Any]:
            fields = payload.model_dump(exclude={"expected_revision", "project_ids"})
            updated = create(service.store, PublicApi(**fields, project_ids=tuple(payload.project_ids)),
                             expected_revision=payload.expected_revision)
            _LOG.info("providers.cloud_template_created", provider_id=payload.provider_id, revision=updated.revision)
            return {"status": "ok", "setup_revision": updated.revision, "provider": one(payload.provider_id)}

        return run(_create)

    @app.post("/control/providers/{provider_id}/diagnostics")
    def control_provider_diagnostics(provider_id: str, payload: DiagnosticsRequest, _: ControlAuth) -> object:
        def _diagnose() -> dict[str, Any]:
            view = service.diagnose(provider_id, probe_chat=payload.probe_chat, model=payload.model)
            _LOG.info("providers.diagnostics", provider_id=provider_id, state=view["reachability"]["state"])
            return {"status": "ok", "provider": view}

        return run(_diagnose)

    @app.put("/control/providers/{provider_id}")
    def control_provider_update(provider_id: str, payload: ProviderUpdate, _: ControlAuth) -> object:
        def _update() -> dict[str, Any]:
            document = payload.model_dump(mode="json", exclude={"expected_revision"})
            current = service.store.load().get(provider_id)
            kept = current.model_dump(mode="json") if current is not None else {}
            if kept.get("launch") is not None and (payload.kind != kept["kind"] or payload.endpoint != kept["endpoint"]):
                # The launch entry names a program PADOS may run; it belongs to 'pados runtime configure'.
                raise SetupError("PROVIDER_LAUNCH_IS_SET_AT_THE_TERMINAL", 409)
            for name in ("artifact_root", "projector", "image_model"):  # an older page that does not know the field
                if name not in payload.model_fields_set:
                    document = {**document, name: kept.get(name)}
            settings_item = parse_settings({**document, "provider_id": provider_id, "launch": kept.get("launch"),
                                            "enabled": kept.get("enabled", False)})
            updated = service.store.update(payload.expected_revision, lambda setup: upsert(setup, settings_item))
            _LOG.info("providers.updated", provider_id=provider_id, revision=updated.revision)
            return {"status": "ok", "setup_revision": updated.revision, "provider": one(provider_id)}

        return run(_update)

    def toggle(provider_id: str, payload: RevisionGuard, enabled: bool) -> dict[str, Any]:
        def change(setup: Any) -> Any:
            if setup.get(provider_id) is None:
                # a provider detected from settings becomes an explicit setup entry the first time it is toggled
                detected = next((item for item, source in service.providers(setup)
                                 if item.provider_id == provider_id and source == "settings"), None)
                if detected is None:
                    raise SetupError("PROVIDER_NOT_CONFIGURED", 404)
                setup = upsert(setup, detected)
            return set_enabled(setup, provider_id, enabled)

        updated = service.store.update(payload.expected_revision, change)
        _LOG.info("providers.toggled", provider_id=provider_id, enabled=enabled, revision=updated.revision)
        return {"status": "ok", "setup_revision": updated.revision, "provider": one(provider_id)}

    @app.delete("/control/providers/{provider_id}")
    def control_provider_remove(provider_id: str, expected_revision: Annotated[int, Query(ge=0)],
                                _: ControlAuth) -> object:
        def _remove() -> dict[str, Any]:
            setup = service.store.load()
            item = setup.get(provider_id)
            if item is None:
                detected = any(found.provider_id == provider_id for found, _source in service.providers(setup))
                raise SetupError("PROVIDER_COMES_FROM_SETTINGS" if detected else "PROVIDER_NOT_CONFIGURED",
                                 409 if detected else 404)
            if provider_id == DETECTED_ID:  # it would come back, enabled, from OLLAMA_BASE_URL
                raise SetupError("PROVIDER_COMES_FROM_SETTINGS", 409)
            uses = provider_uses(settings, service, item)
            if uses:
                raise HTTPException(status_code=409, detail={"code": "PROVIDER_IN_USE", "uses": uses,
                                                             "message": "This provider is in use."})
            updated = service.store.update(expected_revision, lambda current: remove(current, provider_id))
            service.forget(provider_id)
            _LOG.info("providers.removed", provider_id=provider_id, revision=updated.revision)
            return {"status": "ok", "setup_revision": updated.revision, "removed": provider_id}

        return run(_remove)

    @app.post("/control/providers/{provider_id}/enable")
    def control_provider_enable(provider_id: str, payload: RevisionGuard, _: ControlAuth) -> object:
        return run(lambda: toggle(provider_id, payload, True))

    @app.post("/control/providers/{provider_id}/disable")
    def control_provider_disable(provider_id: str, payload: RevisionGuard, _: ControlAuth) -> object:
        return run(lambda: toggle(provider_id, payload, False))

    return service
