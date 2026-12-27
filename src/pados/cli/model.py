# SPDX-License-Identifier: AGPL-3.0-only
"""``pados model``: register a measured local model, authorize it for projects, revoke it.

Three separate steps, on purpose: reachable is not measured, and measured is not authorized. ``register`` only records
measurement evidence. ``authorize`` is a person's decision: it needs a real terminal and a typed confirmation. ``revoke``
only narrows and needs neither. These commands write the two existing operator documents (the model catalog and the
compute-node registrations) and decide nothing at run time: every model call is still checked against both.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import typer

from pados.cli.embedding import embedding_app
from pados.compute_node.device_registry import (
    change_registry,
    load_registry,
    owner_directory,
    with_node,
)
from pados.compute_node.device_registry import registry_path as _registry_path
from pados.compute_node.identity_providers import SecurityProfile
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.registry import LOCAL_MODEL_AUTH_REF, NodeRegistration, NodeRegistry
from pados.config import Settings, get_settings
from pados.connectivity.storage import StoreLockTimeout
from pados.enterprise.classification import DataClassification
from pados.exclusive_inference.live import running_model
from pados.identity.person import NotConfirmed, confirmed
from pados.local_intelligence.catalog_store import CatalogStoreError, ModelCatalogStore
from pados.local_intelligence.declared_identity import OWNER_DECLARED, identity_basis
from pados.local_intelligence.memory_basis import memory_view
from pados.providers.setup import NATIVE_KIND, ProvidersSetupStore, SetupError
from pados.resources.capability_profile import ModelCapabilityProfile
from pados.resources.models import ModelCatalog, ModelRuntimeProfile, profile_from_capability
from pados.runtime_plane.book_repair import MEANINGS, reset
from pados.runtime_plane.reservations import ReservationRefused

model_app = typer.Typer(no_args_is_help=True, help="Local AI models: register a measurement, authorize, revoke.")
model_app.add_typer(embedding_app, name="embedding")
MAX_REPORT_BYTES = 4 * 1024 * 1024
DECLARED_WARNING = ("This server does not say which weights it serves. The authorization names the address and the model name; "
                    "PADOS cannot notice when somebody serves another model under them.")
ModelArgument = Annotated[str, typer.Argument(help="The model_ref shown by 'pados model list'.")]


class ModelCommandError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _catalog_path(settings: Settings) -> Path:
    return Path(settings.model_catalog_path.strip() or owner_directory(settings) / "model-catalog.json").resolve()


def _missing_settings(settings: Settings, tag: str = "") -> list[str]:
    """The lines the owner still has to add to the configuration file. This command does not edit that file.

    An installation finds its catalog and its registry by itself (``pados.install.home.owner_paths``)."""
    wanted = [] if os.environ.get("PADOS_CONFIG_FILE", "").strip() else [(settings.model_catalog_path, "PADOS_MODEL_CATALOG", str(_catalog_path(settings))),
              (settings.compute_nodes_config, "PADOS_COMPUTE_NODES_CONFIG", str(_registry_path(settings)))]
    if tag:
        wanted += [(settings.chat_provider, "PADOS_CHAT_PROVIDER", "ollama"), (settings.chat_model, "PADOS_CHAT_MODEL", tag)]
    return [f"{name}={value}" for current, name, value in wanted if not current.strip()]


def _measured(settings: Settings, model_ref: str) -> ModelCapabilityProfile:
    profiles = ModelCatalogStore(_catalog_path(settings)).load().capability_profiles()
    found = next((item for item in profiles if item.artifact.model_ref == model_ref), None)
    if found is None:
        raise ModelCommandError("MODEL_NOT_REGISTERED")
    return found


def register_report(settings: Settings, report: Path, expected: str) -> ModelCapabilityProfile:
    """Record the measurement of an M3 report. A newer measurement replaces the older one.

    One measurement per runtime and tag: a call names only the tag, so a second one (the tag was pulled again and has a
    new digest) would make every call ambiguous. The new digest needs its own authorization."""
    try:
        if report.stat().st_size > MAX_REPORT_BYTES:
            raise ModelCommandError("PROFILE_REPORT_INVALID")
        document = json.loads(report.read_text(encoding="utf-8"))
        profile = ModelCapabilityProfile.model_validate(document["profile"])  # recomputes and checks the profile id
        description = ModelRuntimeProfile.model_validate(document["catalog_description"])
        # The profile id does not cover the description, so it is derived again. Only the licence is a person's word.
        if description != profile_from_capability(profile, license=description.license):
            raise ModelCommandError("PROFILE_REPORT_INVALID")
    except (OSError, KeyError, TypeError, ValueError):
        raise ModelCommandError("PROFILE_REPORT_INVALID") from None
    if profile.profile_id != expected:
        raise ModelCommandError("PROFILE_ID_UNEXPECTED")

    def add(catalog: ModelCatalog) -> ModelCatalog:
        def other(item: ModelCapabilityProfile) -> bool:
            return (item.artifact.runtime_family, item.artifact.artifact_ref) != (
                profile.artifact.runtime_family, profile.artifact.artifact_ref)

        ref = profile.artifact.model_ref
        return ModelCatalog((*(item for item in catalog if item.model_id != ref), description),
                            (*filter(other, catalog.capability_profiles()), profile), catalog.artifact_locations())

    path = _catalog_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    ModelCatalogStore(path).update(add)
    return profile


def _node_id(model_ref: str) -> str:
    return "lcn-" + hashlib.sha256(f"pados-local-model|{model_ref}".encode()).hexdigest()[:20]


def _authorized_projects(registry: NodeRegistry, model_ref: str) -> tuple[str, ...]:
    wanted = _node_id(model_ref)
    return next((item.project_ids for item in registry.nodes if item.node_id == wanted and item.authorized), ())


def model_endpoint(settings: Settings, profile: ModelCapabilityProfile) -> str:
    """The address the registration records: Ollama's from the settings, any other runtime's from its provider entry."""
    family = profile.artifact.runtime_family
    if family == "ollama":
        return settings.ollama_base_url
    served = running_model()
    if family == NATIVE_KIND and served is not None and served.model == profile.artifact.artifact_ref:
        return served.endpoint
    entries = [item for item in ProvidersSetupStore(settings.providers_setup_path).load().providers if item.kind == family]
    if not entries or entries[0].endpoint is None:
        raise ModelCommandError("PROVIDER_NOT_CONFIGURED")
    return entries[0].endpoint


def authorize_model(settings: Settings, model_ref: str, projects: tuple[str, ...]) -> NodeRegistration:
    endpoint = model_endpoint(settings, _measured(settings, model_ref))
    return grant(settings, registration(model_ref, projects, endpoint=endpoint, node_name="local-model",
                                        ceiling=DataClassification.INTERNAL))


def registration(model_ref: str, projects: tuple[str, ...], *, endpoint: str, node_name: str,
                 ceiling: DataClassification) -> NodeRegistration:
    """One registration per model, so that a project allowed to use one model is not given another."""
    return NodeRegistration(
        node_id=_node_id(model_ref), node_name=node_name, endpoint=endpoint, auth_ref=LOCAL_MODEL_AUTH_REF,
        authorized=True, allowed_capabilities=(NodeCapability.LOCAL_INFERENCE,), max_classification=ceiling,
        project_ids=projects, allowed_models=(model_ref,), security_profile=SecurityProfile.LOCAL_SINGLE_USER)


def with_grant(registry: NodeRegistry, node: NodeRegistration) -> NodeRegistry:
    """The registry after this permission. The projects that the model had stay."""
    before = _authorized_projects(registry, node.allowed_models[0])
    return with_node(registry, node.model_copy(update={"project_ids": tuple(dict.fromkeys((*before, *node.project_ids)))}))


def grant(settings: Settings, node: NodeRegistration, check: Callable[[NodeRegistry], None] = lambda _registry: None) -> NodeRegistration:
    """Write the permission. ``check`` sees the document under its lock and may refuse."""
    def add(registry: NodeRegistry) -> NodeRegistry:
        check(registry)
        return with_grant(registry, node)

    return next(item for item in change_registry(_registry_path(settings), add).nodes if item.node_id == node.node_id)


def revoke_model(settings: Settings, model_ref: str) -> int:
    """Remove the model from every registration, also from those written by hand. Never succeeds without a change."""
    path = _registry_path(settings)
    if not path.is_file():
        raise ModelCommandError("REGISTRATIONS_NOT_FOUND")
    changed = 0

    def remove(registry: NodeRegistry) -> NodeRegistry:
        nonlocal changed
        changed = sum(model_ref in item.allowed_models for item in registry.nodes)
        if not changed:
            raise ModelCommandError("MODEL_NOT_AUTHORIZED")
        return registry.model_copy(update={"nodes": tuple(item.model_copy(update={
            "allowed_models": tuple(ref for ref in item.allowed_models if ref != model_ref),
            "authorized": item.authorized and item.allowed_models != (model_ref,)}) for item in registry.nodes)})

    change_registry(path, remove)
    return changed


def _grants(settings: Settings) -> dict[str, list[str]]:
    """Every authorized model with its projects, over all registrations."""
    nodes = [item for item in load_registry(_registry_path(settings)).nodes if item.authorized]
    return {ref: sorted({project for node in nodes if ref in node.allowed_models for project in node.project_ids})
            for ref in {ref for node in nodes for ref in node.allowed_models}}


def _project_ids(values: list[str]) -> tuple[str, ...]:
    try:
        return tuple(dict.fromkeys(str(UUID(item.strip())) for item in values))
    except ValueError:
        raise ModelCommandError("PROJECT_ID_REQUIRED") from None


def _show(document: Any) -> None:
    typer.echo(json.dumps(document, indent=2, ensure_ascii=False))


def _refuse(exc: Exception) -> typer.Exit:
    typer.echo(f"REFUSED {getattr(exc, 'code', 'MODEL_DOCUMENT_INVALID')}", err=True)
    return typer.Exit(1)


_ERRORS = (ModelCommandError, CatalogStoreError, NotConfirmed, SetupError, OSError, ValueError)


@model_app.command("list")
def model_list() -> None:
    """Registered measurements and who may use them. Changes nothing."""
    settings = get_settings()
    try:
        measured = ModelCatalogStore(_catalog_path(settings)).load().capability_profiles()
        granted = _grants(settings)
        _show({"models": [{
            "model_ref": item.artifact.model_ref, "profile_id": item.profile_id, "runtime_version": item.binding.runtime_version,
            "memory": memory_view(item),
            "authorized_projects": granted.get(item.artifact.model_ref, [])} for item in measured],
            "authorized_without_measurement": sorted(granted.keys() - {item.artifact.model_ref for item in measured}),
            "add_to_env": _missing_settings(settings)})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@model_app.command("register")
def model_register(
    report: Annotated[Path, typer.Argument(help="M3_MODEL_CAPABILITY_PROFILE.json of a measurement on this computer.")],
    profile_id: Annotated[str, typer.Option("--profile-id", help="The mcp-... id the measurement printed.")],
) -> None:
    """Record a measurement. This authorizes nothing; an authorization of exactly this model from before still holds."""
    settings = get_settings()
    try:
        profile = register_report(settings, report.expanduser(), profile_id)
        _show({"registered": profile.artifact.model_ref, "authorized_projects": _grants(settings).get(profile.artifact.model_ref, []),
               "add_to_env": _missing_settings(settings),
               "next": f"pados model authorize {profile.artifact.model_ref} --project <project id>"})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@model_app.command("authorize")
def model_authorize(
    model_ref: ModelArgument,
    project: Annotated[list[str], typer.Option("--project", help="A project id. Repeat for more than one.")],
) -> None:
    """Allow a registered model to work on INTERNAL data of the named projects, on this computer only."""
    settings = get_settings()
    try:
        profile = _measured(settings, model_ref)
        projects = _project_ids(project)
        already = _authorized_projects(load_registry(_registry_path(settings)), model_ref)
        _show({"authorize": model_ref, "projects": projects, "already_authorized": already, "highest_classification": "INTERNAL",
               "endpoint": model_endpoint(settings, profile), "identity": identity_basis(profile.artifact.runtime_family),
               **({"warning": DECLARED_WARNING} if identity_basis(profile.artifact.runtime_family) == OWNER_DECLARED else {})})
        word = profile.profile_id[4:12]
        confirmed(f"Type {word} to authorize this model: ", word)
        node = authorize_model(settings, model_ref, projects)
        _show({"authorized": model_ref, "projects": node.project_ids,
               "add_to_env": _missing_settings(settings, profile.artifact.artifact_ref),
               "next": "Restart PADOS (pados down, pados up; in a checkout: pados serve)."})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@model_app.command("reset-work-list")
def model_reset_work_list() -> None:
    """Set a damaged list of running model work aside. Needs PADOS to be stopped, and changes nothing otherwise."""
    try:
        _show({"set_aside": str(reset(get_settings())), "next": "Start PADOS again."})
    except (ReservationRefused, StoreLockTimeout) as exc:
        for line in MEANINGS.get(exc.code, ()):
            typer.echo(line, err=True)
        raise _refuse(exc) from None


@model_app.command("revoke")
def model_revoke(model_ref: ModelArgument) -> None:
    """Take the authorization away. The next call is refused."""
    settings = get_settings()
    try:
        _show({"revoked": model_ref, "registrations_changed": revoke_model(settings, model_ref)})
    except _ERRORS as exc:
        typer.echo(f"Nothing was revoked. Registrations looked for in: {_registry_path(settings)}", err=True)
        raise _refuse(exc) from None
