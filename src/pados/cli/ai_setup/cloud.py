# SPDX-License-Identifier: AGPL-3.0-only
"""A cloud model behind an OpenAI-compatible address, off until the person allows it for named projects.

Nothing is written before the last question, except a key that the person asked to save. Then the disabled connection is
made, the model is allowed, and the connection is turned on last: whatever stops in between leaves it off.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import httpx

from pados.cli.ai_setup.dialogue import Dialogue, LeftSetup
from pados.cli.ai_setup.projects import Project, choose_projects, say_too_high
from pados.cli.model import _authorized_projects
from pados.cli.model_measure import gateway_ceiling, grant_gateway, read_contract
from pados.cli.provider_key import save_new_key
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.gateway import GatewayBackend
from pados.compute_node.gateway_contract import GatewayContract
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.enterprise.key_store import key_present
from pados.providers.diagnostics import ProviderDiagnostics
from pados.providers.gateway_template import PublicApi, create, preview
from pados.providers.setup import (
    ENV_NAME,
    GATEWAY_KIND,
    ProviderSettings,
    ProvidersSetup,
    ProvidersSetupStore,
    SetupError,
    upsert,
)
from pados.runtime_plane.plan import gateway_model_ref

OPENROUTER = PublicApi("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", context_tokens=32_000,
                       max_output_tokens=2048)
_ENV = "secretref://env/"
_LEVELS = (DataClassification.PUBLIC, DataClassification.INTERNAL)


@dataclass(frozen=True)
class Service:
    """A connection that exists (``entry``), or the answers for one that will be made (``api``)."""

    contract: GatewayContract
    entry: ProviderSettings | None = None
    api: PublicApi | None = None

    @property
    def key_name(self) -> str | None:
        ref = self.contract.auth.auth_ref
        return ref.removeprefix(_ENV) if ref else None


def set_up_cloud(dialogue: Dialogue, settings: Settings) -> bool:
    dialogue.say("cloud.about")
    store = ProvidersSetupStore(settings.providers_setup_path)
    service = _choose_service(dialogue, store)
    _need_key(dialogue, service)
    model = _choose_model(dialogue, settings, service)
    before = _allowed(settings, service, model)
    projects = choose_projects(dialogue, settings, before)
    if "*" in before or {item.project_id for item in projects} <= set(before):
        dialogue.say("granted.already", model=model)
        return False
    service, ceiling = _with_level(dialogue, store, service)
    say_too_high(dialogue, projects, ceiling)
    names = dialogue.names([item.name for item in projects])
    if not dialogue.agree("cloud.summary", model=model, address=service.contract.base_url, projects=names,
                          level=dialogue.text(f"level.{ceiling.value}")):
        dialogue.say("refused")
        raise LeftSetup
    _allow(settings, store, service, model, projects)
    dialogue.say("granted", model=model, projects=names)
    dialogue.say("done.cloud")
    return False  # every call reads these files again


def _choose_service(dialogue: Dialogue, store: ProvidersSetupStore) -> Service:
    entries = [item for item in store.load().providers if item.kind == GATEWAY_KIND]
    taken = {item.provider_id for item in entries}
    options = [dialogue.text("cloud.existing", name=item.display_name or item.provider_id) for item in entries]
    fresh = [("cloud.openrouter", OPENROUTER)] if OPENROUTER.provider_id not in taken else []
    at = dialogue.choose("cloud.title", [*options, *(dialogue.text(key) for key, _ in fresh), dialogue.text("cloud.other")])
    if at < len(entries):
        return Service(read_contract(entries[at]), entry=entries[at])
    api = fresh[0][1] if at - len(entries) < len(fresh) else _other_api(dialogue, taken)
    return Service(preview(store, api)[0], api=api)


def _other_api(dialogue: Dialogue, taken: set[str]) -> PublicApi:
    url = dialogue.line("cloud.url")
    host = httpx.URL(url).host if url.startswith("https://") else ""
    if not host:
        raise SetupError("PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS")
    name = dialogue.line("cloud.env")
    if not ENV_NAME.fullmatch(name):  # perhaps the key itself: it is not repeated
        raise SetupError("PROVIDER_AUTH_ENV_NAME_INVALID")
    short = host.removeprefix("api.")[:36]
    provider_id = next(item for item in (short, *(f"{short}-{n}" for n in range(2, 99))) if item not in taken)
    return replace(OPENROUTER, provider_id=provider_id, display_name=host[:80], base_url=url, auth_env=name)


def _need_key(dialogue: Dialogue, service: Service) -> None:
    name, address = service.key_name, service.contract.base_url
    if name is None:
        return
    if key_present(name, address):
        dialogue.say("key.found", name=name)
        return
    if not dialogue.agree("key.ask", name=name, address=address):
        dialogue.say("key.without")
        raise LeftSetup
    save_new_key(name, address, (dialogue.text("key.first"), dialogue.text("key.again")))
    dialogue.say("key.saved", name=name)


def _choose_model(dialogue: Dialogue, settings: Settings, service: Service) -> str:
    dialogue.say("cloud.looking", address=service.contract.base_url)
    backend = ProviderDiagnostics(settings).narrowed_gateway(service.entry, service.contract) if service.entry is not None \
        else GatewayBackend(service.contract.provider_id, contract=service.contract)
    found = sorted({str(item["model"]) for item in backend.discover_detailed()}, key=lambda name: (not is_free(name), name))
    if not found:
        dialogue.say("cloud.empty")
        raise LeftSetup
    return found[dialogue.find("cloud.model", [f"{name} [{dialogue.text('cloud.free')}]" if is_free(name) else name for name in found])]


def is_free(model: str) -> bool:
    """OpenRouter's own mark in the name. PADOS knows no prices, so no other model is called free."""
    return model.endswith(":free")


def _allowed(settings: Settings, service: Service, model: str) -> tuple[str, ...]:
    if service.entry is None or not service.entry.enabled:
        return ()
    ref = gateway_model_ref(service.entry.provider_id, model, service.contract)
    granted = _authorized_projects(load_registry(registry_path(settings)), ref)
    return tuple(item for item in granted if service.entry.admits_project(item))


def _with_level(dialogue: Dialogue, store: ProvidersSetupStore, service: Service) -> tuple[Service, DataClassification]:
    """A new connection gets its level here; one that exists keeps its own."""
    if service.entry is not None:
        return service, gateway_ceiling(service.entry, service.contract)
    assert service.api is not None
    level = _LEVELS[dialogue.choose("cloud.level", [dialogue.text(f"cloud.level.{item.value}") for item in _LEVELS])]
    api = replace(service.api, max_classification=level)
    return Service(preview(store, api)[0], api=api), level


def _allow(settings: Settings, store: ProvidersSetupStore, service: Service, model: str, projects: tuple[Project, ...]) -> None:
    ids = tuple(item.project_id for item in projects)
    entry, setup = service.entry, store.load()
    if entry is None:
        assert service.api is not None
        setup = create(store, replace(service.api, project_ids=ids), expected_revision=setup.revision)
        entry = setup.get(service.api.provider_id)
        assert entry is not None
    contract = read_contract(entry)
    if contract != service.contract or setup.get(entry.provider_id) != entry:  # not what the person was shown
        raise SetupError("PROVIDERS_SETUP_REVISION_CONFLICT", 409)
    grant_gateway(settings, gateway_model_ref(entry.provider_id, model, contract), ids, gateway_ceiling(entry, contract))
    _turn_on(store, setup, entry, ids)


def _turn_on(store: ProvidersSetupStore, setup: ProvidersSetup, entry: ProviderSettings, ids: tuple[str, ...]) -> None:
    scope = entry.project_ids if "*" in entry.project_ids else tuple(dict.fromkeys((*entry.project_ids, *ids)))
    ready = entry.model_copy(update={"enabled": True, "project_ids": scope})
    if ready != entry:
        store.update(setup.revision, lambda current: upsert(current, ready))
