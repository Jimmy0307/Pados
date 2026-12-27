# SPDX-License-Identifier: AGPL-3.0-only
"""A gateway contract for an OpenAI-compatible public API, made from a few answers instead of written by hand.

It writes the same contract file a person would write, through the same validation, beside the provider setup, and adds
a DISABLED provider entry. Nothing is contacted. The key is named by its environment variable only. No price is filled
in, because PADOS does not know what the owner pays. Using a model still needs the provider to be enabled and the model
to be authorized for a project at the terminal.

The contract is for the internet only (``public_only``). A server in the house or the company is reached as a device, or
as an enterprise gateway with a contract written for it.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

from pados.compute_node.gateway_contract import (
    GATEWAY_CONTRACT_SCHEMA,
    ContractError,
    GatewayContract,
    gateway_base_url,
    is_loopback_host,
    parse_gateway_contract,
)
from pados.connectivity.public_address import is_public_address
from pados.connectivity.storage import atomic_write_json, store_lock
from pados.enterprise.classification import DataClassification
from pados.providers.setup import (
    ENV_NAME,
    GATEWAY_KIND,
    ProviderSettings,
    ProvidersSetup,
    ProvidersSetupStore,
    SetupError,
    parse_settings,
    upsert,
)

FOLDER = "gateway-contracts"
_ENV = "secretref://env/"
OutputField = Literal["max_tokens", "max_completion_tokens"]


@dataclass(frozen=True)
class PublicApi:
    provider_id: str
    display_name: str
    base_url: str  # as the vendor documents it, with its version part, e.g. https://api.example.com/v1
    auth_env: str  # the NAME of the environment variable that holds the key
    context_tokens: int
    max_output_tokens: int = 1024
    output_field: OutputField = "max_tokens"  # newer reasoning models accept only max_completion_tokens
    send_temperature: bool = True  # some models refuse the field
    max_classification: DataClassification = DataClassification.PUBLIC
    project_ids: tuple[str, ...] = ()
    timeout_seconds: int = 60


def contract_document(api: PublicApi) -> dict[str, Any]:
    body: dict[str, Any] = {"model": "{{model}}", "messages": "{{messages}}", api.output_field: "{{max_output_tokens}}"}
    if api.send_temperature:
        body["temperature"] = "{{temperature}}"
    models = {"method": "GET", "path": "/models"}
    return {
        "schema_version": GATEWAY_CONTRACT_SCHEMA, "provider_id": api.provider_id, "display_name": api.display_name,
        "base_url": api.base_url, "public_only": True, "auth": {"scheme": "bearer", "auth_ref": f"{_ENV}{api.auth_env}"},
        "health": {"route": models}, "discovery": {"route": models, "models_path": "data", "id_field": "id"},
        # No model_path: these services answer with a dated name for the model that was asked for.
        "chat": {"route": {"method": "POST", "path": "/chat/completions"}, "request_template": body,
                 "text_path": "choices[0].message.content", "finish_reason_path": "choices[0].finish_reason",
                 "truncated_values": ["length"], "usage_prompt_path": "usage.prompt_tokens",
                 "usage_completion_path": "usage.completion_tokens"},
        "timeouts": {"connect_seconds": 5, "read_seconds": api.timeout_seconds, "probe_seconds": 10},
        "max_context_tokens": api.context_tokens,
        "policy": {"max_classification": api.max_classification.value, "execution_enabled": True}}


def needs_adding_again(contract: GatewayContract) -> bool:
    """Whether the contract is what this form wrote before it asked for public addresses. The rule is not switched on
    for it: the form took a server in a private network too, and nothing in the file tells the two apart."""
    template, ref = contract.chat.request_template, contract.auth.auth_ref or ""
    if contract.public_only or contract.is_loopback or not ref.startswith(_ENV):
        return False
    read = contract.timeouts.read_seconds
    api = PublicApi(contract.provider_id, contract.display_name, contract.base_url, ref.removeprefix(_ENV),
                    contract.max_context_tokens, send_temperature="temperature" in template,
                    output_field="max_completion_tokens" if "max_completion_tokens" in template else "max_tokens",
                    max_classification=contract.policy.max_classification, timeout_seconds=int(read))
    document = {key: value for key, value in contract_document(api).items() if key != "public_only"}
    try:
        return parse_gateway_contract(document) == contract
    except ContractError:
        return False


def _may_be_public(host: str) -> bool:
    """A name is judged when the connection is made; what it leads to now may be something else then."""
    try:
        return is_public_address(host)
    except ValueError:
        return not is_loopback_host(host)


def _checked(api: PublicApi, folder: Path) -> tuple[GatewayContract, ProviderSettings]:
    if not ENV_NAME.fullmatch(api.auth_env):  # before anything else: a key pasted here must not travel further
        raise SetupError("PROVIDER_AUTH_ENV_NAME_INVALID")
    if api.max_classification not in {DataClassification.PUBLIC, DataClassification.INTERNAL}:
        raise SetupError("PROVIDER_CLOUD_CLASSIFICATION_TOO_HIGH")
    url = gateway_base_url(api.base_url)
    if url is None or not url.startswith("https://") or not _may_be_public(httpx.URL(url).host):
        raise SetupError("PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS")
    entry = parse_settings({
        "provider_id": api.provider_id, "kind": GATEWAY_KIND, "display_name": api.display_name, "enabled": False,
        "contract_path": str(folder / f"{api.provider_id}.json"), "timeout_seconds": api.timeout_seconds,
        "context_window": api.context_tokens, "project_ids": api.project_ids, "capability_requirement": "TEXT_CHAT",
        "max_classification": api.max_classification.value, "limits": {"max_output_tokens": api.max_output_tokens}})
    try:
        return parse_gateway_contract(contract_document(api)), entry
    except ContractError as exc:
        raise SetupError(str(exc)) from None


def preview(store: ProvidersSetupStore, api: PublicApi) -> tuple[GatewayContract, ProviderSettings]:
    """What ``create`` would write, checked the same way. Nothing is written and nothing is contacted."""
    return _checked(api, store.path.resolve().parent / FOLDER)


def create(store: ProvidersSetupStore, api: PublicApi, *, expected_revision: int) -> ProvidersSetup:
    """Write the contract and the disabled entry. An entry that exists is never replaced."""
    folder = store.path.resolve().parent / FOLDER
    contract, entry = _checked(api, folder)

    def change(setup: ProvidersSetup) -> ProvidersSetup:
        if setup.get(api.provider_id) is not None:
            raise SetupError("PROVIDER_ID_IN_USE", 409)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{api.provider_id}.json"
        try:
            with store_lock(path):
                atomic_write_json(path, contract.model_dump(mode="json"))
        except OSError:
            raise SetupError("PROVIDER_CONTRACT_NOT_WRITTEN", 503) from None
        return upsert(setup, entry)

    return store.update(expected_revision, change)
