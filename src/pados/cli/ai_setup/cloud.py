# SPDX-License-Identifier: AGPL-3.0-only
"""A cloud model behind an OpenAI-compatible address, off until the person allows it for named projects.

Nothing is written before the last question, except a key that the person asked to save. Then the disabled connection is
made without a project, and the permission and the connection are written together (``grants``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

import httpx

from pados.cli.ai_setup.dialogue import Dialogue, LeftSetup, plain_name
from pados.cli.ai_setup.grants import Plan, carry_out, planned, reach
from pados.cli.ai_setup.projects import Project, choose_projects, project_names, within
from pados.cli.model_measure import gateway_ceiling, read_contract
from pados.cli.provider_key import save_new_key
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.gateway import GatewayBackend
from pados.compute_node.gateway_contract import GatewayContract, gateway_base_url
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.enterprise.key_store import key_present
from pados.providers.diagnostics import ProviderDiagnostics
from pados.providers.gateway_template import PublicApi, create, preview
from pados.providers.setup import (
    ENV_NAME,
    GATEWAY_KIND,
    ProviderSettings,
    ProvidersSetupStore,
    SetupError,
)

OPENROUTER = PublicApi("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", context_tokens=32_000,
                       max_output_tokens=2048)
_HOST = re.compile(r"[a-z0-9][a-z0-9.-]*")
NODES = "PADOS_COMPUTE_NODES_CONFIG="
_ENV = "secretref://env/"
_LEVELS = (DataClassification.PUBLIC, DataClassification.INTERNAL)


@dataclass(frozen=True)
class Service:
    """A connection that exists, or the answers (``api``) for one that will be made and its entry as it will be."""

    contract: GatewayContract
    entry: ProviderSettings
    api: PublicApi | None = None

    @property
    def key_name(self) -> str | None:
        ref = self.contract.auth.auth_ref
        return ref.removeprefix(_ENV) if ref else None


def set_up_cloud(dialogue: Dialogue, settings: Settings, missing: tuple[str, ...]) -> bool:
    dialogue.say("cloud.about")
    store = ProvidersSetupStore(settings.providers_setup_path)
    service = _choose_service(dialogue, store)
    _need_key(dialogue, service)
    model = _choose_model(dialogue, settings, service)
    chosen = choose_projects(dialogue, settings, _allowed(settings, service, model))
    service, ceiling = _with_level(dialogue, store, service)
    projects = within(dialogue, chosen, ceiling)
    plan = planned(settings, service.entry, service.contract, model, tuple(item.project_id for item in projects))
    if not plan.gains:
        dialogue.say("granted.already", model=model)
    else:
        _ask(dialogue, settings, service, plan, model, projects, ceiling)
        if service.api is not None:
            create(store, service.api, expected_revision=store.load().revision)
        carry_out(settings, store, plan, model)
        dialogue.say("granted", model=model, projects=dialogue.names([item.name for item in projects]))
    lines = tuple(line for line in missing if line.startswith(NODES))
    if lines:
        dialogue.lines("checkout.missing", lines)
    else:
        dialogue.say("done.cloud")
    return False  # every call reads these files again


def _ask(dialogue: Dialogue, settings: Settings, service: Service, plan: Plan, model: str, projects: tuple[Project, ...],
         ceiling: DataClassification) -> None:
    """Everything that the answer changes, also what the person did not choose."""
    dialogue.say("cloud.summary", model=model, address=service.contract.base_url, level=dialogue.text(f"level.{ceiling.value}"),
                 projects=dialogue.names([item.name for item in projects]))
    if service.api is None and not plan.now.enabled:
        dialogue.say("cloud.turned_on")
    if extras := plan.extras(model):
        names = project_names(dialogue, settings, {project for _, project in extras})
        dialogue.lines("cloud.extra", [dialogue.text("cloud.extra.item", model=other, project=names[project],
                                                     level=dialogue.text(f"level.{level.value}"))
                                       for (other, project), level in sorted(extras.items(), key=lambda item: item[0])])
    if plan.outside:
        outside = project_names(dialogue, settings, plan.outside)
        dialogue.say("cloud.outside", projects=dialogue.names(sorted(outside.values())))
    if not dialogue.agree("cloud.ask"):
        dialogue.say("refused")
        raise LeftSetup


def _choose_service(dialogue: Dialogue, store: ProvidersSetupStore) -> Service:
    entries = [item for item in store.load().providers if item.kind == GATEWAY_KIND]
    taken = {item.provider_id for item in entries}
    options = [dialogue.text("cloud.existing", name=item.display_name or item.provider_id) for item in entries]
    fresh = [("cloud.openrouter", OPENROUTER)] if OPENROUTER.provider_id not in taken else []
    at = dialogue.choose("cloud.title", [*options, *(dialogue.text(key) for key, _ in fresh), dialogue.text("cloud.other")])
    if at < len(entries):
        return Service(read_contract(entries[at]), entries[at])
    api = fresh[0][1] if at - len(entries) < len(fresh) else _other_api(dialogue, taken)
    return Service(*preview(store, api), api)


def _other_api(dialogue: Dialogue, taken: set[str]) -> PublicApi:
    url = dialogue.line("cloud.url")
    try:
        host = httpx.URL(url).raw_host.decode("ascii") if url.startswith("https://") else ""
    except httpx.InvalidURL:
        host = ""
    if not _HOST.fullmatch(host):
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
    elif dialogue.agree("key.ask", name=name, address=address):
        save_new_key(name, address, (dialogue.text("key.first"), dialogue.text("key.again")))
        dialogue.say("key.saved", name=name)
    else:
        dialogue.say("key.without")
        raise LeftSetup
    if not _is_built_in(service) and not dialogue.agree("key.send", name=name, address=address):
        dialogue.say("refused")
        raise LeftSetup


def _is_built_in(service: Service) -> bool:
    """The address and the name of its key come from PADOS, not from something that a person typed or somebody told them."""
    return (service.contract.base_url, service.key_name) == (gateway_base_url(OPENROUTER.base_url), OPENROUTER.auth_env)


def _choose_model(dialogue: Dialogue, settings: Settings, service: Service) -> str:
    dialogue.say("cloud.looking" if service.key_name else "cloud.looking.open", address=service.contract.base_url)
    backend = ProviderDiagnostics(settings).narrowed_gateway(service.entry, service.contract) if service.api is None \
        else GatewayBackend(service.contract.provider_id, contract=service.contract)
    listed = {str(item["model"]) for item in backend.discover_detailed()}
    found = sorted(filter(plain_name, listed), key=lambda name: (not is_free(name), name))
    if len(found) < len(listed):
        dialogue.say("cloud.hidden", count=len(listed) - len(found))
    if not found:
        dialogue.say("cloud.empty")
        raise LeftSetup
    return found[dialogue.find("cloud.model", [f"{name} [{dialogue.text('cloud.free')}]" if is_free(name) else name for name in found])]


def is_free(model: str) -> bool:
    """OpenRouter's own mark in the name. PADOS knows no prices, so no other model is called free."""
    return model.endswith(":free")


def _allowed(settings: Settings, service: Service, model: str) -> tuple[str, ...]:
    usable = reach(service.entry, service.contract, load_registry(registry_path(settings)))
    return tuple(project for name, project in usable if name == model)


def _with_level(dialogue: Dialogue, store: ProvidersSetupStore, service: Service) -> tuple[Service, DataClassification]:
    """A new connection gets its level here; one that exists keeps its own."""
    if service.api is None:
        return service, gateway_ceiling(service.entry, service.contract)
    level = _LEVELS[dialogue.choose("cloud.level", [dialogue.text(f"cloud.level.{item.value}") for item in _LEVELS])]
    api = replace(service.api, max_classification=level)
    return Service(*preview(store, api), api), level
