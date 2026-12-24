# SPDX-License-Identifier: AGPL-3.0-only
"""Reads the configuration of each integration with the product's own loaders and says what is missing.

Files only: nothing is contacted and no program is run. The answer carries names, counts and closed codes. It never
carries a secret, a full tenant id, a client id, a private path or text from an exception.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import PurePath
from urllib.parse import urlsplit

from pados.compute_node.gateway_contract import ContractError, GatewayContract, load_gateway_contract
from pados.config import Settings
from pados.enterprise.key_store import issuer_address, key_present
from pados.external_integrations.model import Entry, Missing, State, checked
from pados.external_integrations.stand_in import stand_in
from pados.identity.actors import load_actor_directory
from pados.identity.oidc.config import ENTRA_MULTI_TENANT, OidcConfig, ProviderConfig, load_oidc_config
from pados.identity.oidc.errors import OidcFailure
from pados.project_knowledge.indexing import LocalEmbedder
from pados.providers.setup import GATEWAY_KIND, ProviderSettings, ProvidersSetupStore, SetupError
from pados.remote.app import presence_verifier
from pados.remote.config import RemoteConfig
from pados.remote.deployment import check_remote_deployment
from pados.remote.scanner import build_scanner

_CODE = re.compile(r"[A-Z][A-Z0-9_]{3,95}")
REMOTE_CONFIG_UNREADABLE = "REMOTE_CONFIG_UNREADABLE"
SETTING, VARIABLE = "SETTING_NOT_SET", "ENVIRONMENT_VARIABLE_NOT_SET"
OPENAI_PATH = "/chat/completions"


def closed_code(error: Exception, fallback: str) -> str:
    """The code an error carries, or ``fallback``: its text could hold a path or a piece of the file."""
    text = str(error)
    return text if _CODE.fullmatch(text) else fallback


def _invalid(entry_id: str, code: str, reason: str | None = None) -> Entry:
    return Entry(entry_id, State.INVALID, code=code, reason=reason)


# --- sign-in providers --------------------------------------------------------------------------------------------
def shown_tenant(provider: ProviderConfig) -> str:
    tenant = provider.tenant or ""
    return tenant if tenant in ENTRA_MULTI_TENANT else f"{tenant[:8]}…"


def _provider_entry(settings: Settings, provider: ProviderConfig, bound: int, environ: Mapping[str, str]) -> Entry:
    missing = [
        *([] if settings.identity_sessions_enabled else [Missing(SETTING, "PADOS_IDENTITY_SESSIONS_ENABLED")]),
        *([] if key_present(provider.client_secret_env, issuer_address(provider.discovery_issuer), environ) else [Missing(VARIABLE, provider.client_secret_env)]),
        *([] if bound else [Missing("NOBODY_MAY_SIGN_IN", "PADOS_IDENTITY_ACTORS_CONFIG")]),
    ]
    facts: dict[str, str | int | bool] = {"redirect_uri": provider.redirect_uri, "people_bound": bound}
    if provider.kind == "entra":
        facts["tenant"] = shown_tenant(provider)
    return checked(provider.id, tuple(missing), facts)


def sign_in_entries(settings: Settings, kind: str, environ: Mapping[str, str]) -> tuple[Entry, ...]:
    setting = "PADOS_IDENTITY_OIDC_CONFIG"
    try:
        config: OidcConfig | None = load_oidc_config(settings.identity_oidc_config, settings.identity_origins)
    except OidcFailure as error:
        return (_invalid(setting, error.code, error.reason),)
    if config is None:
        return (checked(kind, (Missing(SETTING, setting),), {}),)
    providers = [provider for provider in config.providers if provider.kind == kind]
    if not providers:
        return (checked(kind, (Missing("PROVIDER_ENTRY_MISSING", kind),), {}),)
    try:
        bound = len(load_actor_directory(settings.identity_actors_config))
    except OidcFailure as error:
        return (_invalid("PADOS_IDENTITY_ACTORS_CONFIG", error.code, error.reason),)
    return tuple(_provider_entry(settings, provider, bound, environ) for provider in providers)


# --- company gateway and paid model API: both are connections of the gateway kind ---------------------------------
def speaks_openai(contract: GatewayContract) -> bool:
    return contract.chat.route.path.endswith(OPENAI_PATH)


def _connection_entry(item: ProviderSettings, contract: GatewayContract, environ: Mapping[str, str]) -> Entry:
    reference = contract.auth.auth_ref
    variable = reference.removeprefix("secretref://env/") if reference else None
    missing = [
        *([Missing(VARIABLE, variable)] if variable and not key_present(variable, contract.base_url, environ) else []),
        *([] if item.enabled else [Missing("CONNECTION_IS_OFF", item.provider_id)]),
    ]
    return checked(item.provider_id, tuple(missing), {
        "host": urlsplit(contract.base_url).hostname or "", "stand_in": stand_in(contract.base_url) is not None,
        "may_send_text": contract.policy.execution_enabled})


def connection_entries(settings: Settings, integration_id: str, environ: Mapping[str, str]) -> tuple[Entry, ...]:
    """The API card lists only contracts in the OpenAI chat format. PADOS cannot tell who runs the server behind one,
    so a company gateway with that format is on both cards; a contract that cannot be read is on both too."""
    try:
        setup = ProvidersSetupStore(settings.providers_setup_path).load()
    except SetupError as error:
        return (_invalid("PADOS_PROVIDERS_SETUP", error.code),)
    found: list[Entry] = []
    for item in setup.providers:
        if item.kind != GATEWAY_KIND or item.contract_path is None:
            continue
        try:
            contract = load_gateway_contract(item.contract_path)
        except ContractError as error:
            found.append(_invalid(item.provider_id, closed_code(error, "GATEWAY_CONTRACT_INVALID")))
            continue
        if integration_id == "gateway" or speaks_openai(contract):
            found.append(_connection_entry(item, contract, environ))
    return tuple(found) or (checked(integration_id, (Missing("CONNECTION_MISSING", "PADOS_PROVIDERS_SETUP"),), {}),)


# --- remote configuration: WebAuthn and the scanner ---------------------------------------------------------------
def load_remote(settings: Settings) -> RemoteConfig | None:
    """``None`` when unset. Every problem is a ``ValueError`` with a closed code."""
    if not settings.remote_config.strip():
        return None
    try:
        return RemoteConfig.load(settings.remote_config)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise ValueError(closed_code(error, REMOTE_CONFIG_UNREADABLE)) from None


def webauthn_entries(settings: Settings) -> tuple[Entry, ...]:
    name = "PADOS_REMOTE_CONFIG"
    try:
        config = load_remote(settings)
        if config is None:
            return (checked("webauthn", (Missing(SETTING, name),), {}),)
        verifier = presence_verifier(config)
    except ValueError as error:
        return (_invalid(name, closed_code(error, REMOTE_CONFIG_UNREADABLE)),)
    deployment = check_remote_deployment(settings, remote_bind_host=config.bind_host)
    if not deployment.ok:
        return (_invalid(name, deployment.violations[0]),)
    approvers = [actor for actor in config.registry.actors() if actor.may_approve]
    devices = sum(len(actor.presence_credentials) for actor in approvers)
    missing = [
        *([] if verifier else [Missing("PRESENCE_NOT_SET", "presence")]),
        *([] if approvers else [Missing("NOBODY_MAY_APPROVE", "may_approve")]),
        *([] if devices else [Missing("NO_DEVICE_REGISTERED", "presence_credentials")]),
    ]
    return (checked("webauthn", tuple(missing), {"approvers": len(approvers), "devices": devices,
                                                 "stand_in": any(map(stand_in, config.presence_origins))}),)


def scanner_settings(settings: Settings) -> dict[str, str | None]:
    """The scanner of each use. Knowledge imports use the remote scanner when they have none of their own."""
    own = settings.knowledge_malware_scanner.strip()
    try:
        config = load_remote(settings)
    except ValueError:
        if own:  # the import does not read the remote configuration then
            return {"knowledge": own}
        raise
    remote = config.malware_scanner if config is not None else None
    uses: dict[str, str | None] = {"knowledge": own or remote}
    return uses if config is None else {**uses, "remote_uploads": remote}


def _scanner_entry(use: str, setting: str | None) -> Entry:
    if setting is None:
        name = "PADOS_KNOWLEDGE_MALWARE_SCANNER" if use == "knowledge" else "malware_scanner"
        return checked(use, (Missing(SETTING, name),), {})
    try:
        build_scanner(setting)
    except (ValueError, AttributeError) as error:
        return _invalid(use, closed_code(error, "REMOTE_CONFIG_MALWARE_SCANNER_UNSUPPORTED"))
    return checked(use, (), {"program": PurePath(setting.partition(":")[2]).name})


def scanner_entries(settings: Settings) -> tuple[Entry, ...]:
    try:
        uses = scanner_settings(settings)
    except ValueError as error:
        return (_invalid("PADOS_REMOTE_CONFIG", str(error)),)
    return tuple(_scanner_entry(use, setting) for use, setting in uses.items())


# --- private documents --------------------------------------------------------------------------------------------
@lru_cache(maxsize=2)
def _embedder(enabled: bool) -> LocalEmbedder:
    return LocalEmbedder(enabled=enabled)  # kept, because it remembers which model files it has verified


def corpus_entries(settings: Settings) -> tuple[Entry, ...]:
    """PADOS has no setting for the documents of a benchmark, so this is never ``CONFIGURED``."""
    reason = _embedder(settings.knowledge_embedding_enabled).unavailable()
    missing = (Missing("DOCUMENTS_ARE_NAMED_WHEN_IT_RUNS", "--folder, --questions"),
               *((Missing("LOCAL_MODEL_NOT_USABLE", reason),) if reason else ()))
    return (checked("corpus", missing, {"local_model": reason is None}),)


def entries_of(settings: Settings, integration_id: str, environ: Mapping[str, str]) -> tuple[Entry, ...]:
    if integration_id in {"entra", "google"}:
        return sign_in_entries(settings, integration_id, environ)
    if integration_id in {"gateway", "api_provider"}:
        return connection_entries(settings, integration_id, environ)
    readers = {"webauthn": webauthn_entries, "clamav": scanner_entries, "corpus": corpus_entries}
    return readers[integration_id](settings)
