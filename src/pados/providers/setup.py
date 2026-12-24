# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-only provider setup (``pados.providers.setup.v1``): connection settings and narrowing policy per provider.

One private JSON file under the runtime directory (``PADOS_PROVIDERS_SETUP``, default ``runtime/local/providers.json``)
holds, per provider: kind, enabled flag, endpoint (local runtimes) or private gateway contract path, timeout, context
window, the capability requirement it is meant for, project scope, data classification ceiling, resource limits and the
NAME of the environment variable that holds its key. It never holds a key value: a credential-looking value anywhere
refuses the write. It is written atomically with owner-only permissions under the store lock, with an optimistic
``revision`` so two editors never overwrite each other.

This file is not a model catalog, router or authority. Models and measured capabilities stay in the operator
``ModelCatalog``; authorization stays with the compute-node registrations. The setup can only NARROW: a disabled
provider or a project outside its scope is refused by the consumer binding
(``pados.providers.execution_binding``), and nothing here can make a model usable.
"""
from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from pados.compute_node.config import is_private_host, private_http_url
from pados.connectivity.storage import atomic_write_json, store_lock
from pados.enterprise.classification import DataClassification
from pados.enterprise.secrets import looks_like_secret, reserved_env_name
from pados.local_intelligence.runtimes import loopback_endpoint

SETUP_SCHEMA = "pados.providers.setup.v1"
MAX_SETUP_BYTES = 256 * 1024
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
LOCAL_KINDS = ("ollama", "llama_cpp", "llama_cpp_native", "openai_compatible", "mlx_openai_compatible")
GATEWAY_KIND = "enterprise_gateway"
NATIVE_KIND = "llama_cpp_native"
IMAGE_KIND = "openai_compatible"
ProviderKind = Literal["ollama", "llama_cpp", "llama_cpp_native", "openai_compatible", "mlx_openai_compatible",
                       "enterprise_gateway"]
SESSION_PROVIDER_ID = "exclusive-session"  # the model of a running exclusive session; never a setup entry
Requirement = Literal["STRUCTURED_OUTPUT", "TEXT_SUMMARY", "TEXT_CHAT"]


def loopback_port(endpoint: str | None) -> int | None:
    """The port of an ``http://127.0.0.1:<port>`` endpoint, the only address PADOS starts a server on.

    ``localhost`` is refused: it can lead to ``[::1]``, where another program may answer."""
    match = re.fullmatch(r"http://127\.0\.0\.1:(\d{2,5})/?", endpoint or "")
    port = int(match.group(1)) if match else 0
    return port if 1024 <= port <= 65_535 else None


class SetupError(Exception):
    """A refused setup change: one closed code and its HTTP status."""

    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class ResourceLimits(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_concurrent_calls: int = Field(default=1, ge=1, le=16)
    max_output_tokens: int = Field(default=1024, ge=1, le=32_768)


class RuntimeLaunch(BaseModel):
    """How PADOS starts this provider's own ``llama-server``: a closed set of options, no free-form flag.

    It names a program to run, so only the terminal can write it (``pados runtime configure``); the HTTP API refuses
    any change to it, with any credential."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    executable: str = Field(max_length=400)
    model: str = Field(max_length=400)
    projector: str | None = Field(default=None, max_length=400)  # the file with which the model sees pictures
    context_tokens: int = Field(default=8192, ge=512, le=262_144)
    gpu_layers: int | Literal["auto", "all"] = "auto"
    cpu_moe_layers: int | None = Field(default=None, ge=0, le=512)
    threads: int | None = Field(default=None, ge=1, le=256)
    ready_timeout_seconds: int = Field(default=600, ge=5, le=3600)

    @field_validator("executable", "model", "projector")
    @classmethod
    def local_file(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if "\x00" in value or not Path(value).is_absolute() or value.startswith(("\\\\", "//")):
            raise ValueError("PROVIDER_LAUNCH_PATH_MUST_BE_LOCAL_ABSOLUTE")
        return value


class ProviderSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,39}$")
    kind: ProviderKind
    display_name: str = Field(default="", max_length=80)
    enabled: bool = False
    endpoint: str | None = Field(default=None, max_length=200)
    contract_path: str | None = Field(default=None, max_length=400)
    timeout_seconds: int = Field(default=30, ge=1, le=600)
    context_window: int | None = Field(default=None, ge=256, le=2_000_000)
    capability_requirement: Requirement | None = None
    project_ids: tuple[str, ...] = Field(default=(), max_length=64)
    max_classification: DataClassification = DataClassification.PUBLIC
    limits: ResourceLimits = Field(default_factory=ResourceLimits)
    auth_env: str | None = None  # the NAME of an environment variable; resolved as secretref://env/<NAME>
    # llama.cpp reports a file path but no digest. PADOS hashes the served file itself, only inside this directory.
    artifact_root: str | None = Field(default=None, max_length=400)
    # The projector file of a server that somebody else starts. It is part of the model's digest: another one needs a
    # new measurement and authorization. A server that PADOS starts names it in ``launch``.
    projector: str | None = Field(default=None, max_length=400)
    launch: RuntimeLaunch | None = None
    # The model this server makes pictures with (/v1/images/generations). None: PADOS never asks it for one.
    image_model: str | None = Field(default=None, min_length=1, max_length=160)

    @field_validator("auth_env")
    @classmethod
    def env_name(cls, value: str | None) -> str | None:
        if value is not None and not ENV_NAME.fullmatch(value):
            raise ValueError("PROVIDER_AUTH_ENV_NAME_INVALID")
        if value is not None and reserved_env_name(value):
            raise ValueError("PROVIDER_AUTH_ENV_RESERVED")
        return value

    @field_validator("project_ids")
    @classmethod
    def projects(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not re.fullmatch(r"\*|[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}", item) for item in value):
            raise ValueError("PROVIDER_PROJECT_ID_INVALID")
        return tuple(dict.fromkeys(value))

    @model_validator(mode="after")
    def native_fields(self) -> ProviderSettings:
        if self.kind != NATIVE_KIND and (self.artifact_root is not None or self.launch is not None):
            raise ValueError("PROVIDER_ARTIFACT_ROOT_ONLY_FOR_LLAMA_CPP_NATIVE")
        if self.artifact_root is not None and ("\x00" in self.artifact_root
                                               or not Path(self.artifact_root).is_absolute()):
            raise ValueError("PROVIDER_ARTIFACT_ROOT_MUST_BE_ABSOLUTE")
        if self.projector is not None and (self.artifact_root is None or self.launch is not None or "\x00" in self.projector
                                           or self.projector.startswith(("\\\\", "//"))
                                           or not Path(self.projector).is_absolute()):
            raise ValueError("PROVIDER_PROJECTOR_NEEDS_AN_ABSOLUTE_PATH_AND_A_MODEL_FOLDER")
        if self.launch is not None and loopback_port(self.endpoint) is None:
            raise ValueError("PROVIDER_LAUNCH_NEEDS_A_LOOPBACK_ENDPOINT")
        if self.image_model is not None and (self.kind != IMAGE_KIND or loopback_port(self.endpoint) is None):
            raise ValueError("PROVIDER_IMAGES_ONLY_FROM_A_SERVER_ON_THIS_COMPUTER")
        return self

    @model_validator(mode="after")
    def kind_fields(self) -> ProviderSettings:
        if self.kind == GATEWAY_KIND:
            if self.contract_path is None or "\x00" in self.contract_path or not Path(self.contract_path).is_absolute():
                raise ValueError("PROVIDER_GATEWAY_CONTRACT_PATH_REQUIRED")
            if self.endpoint is not None or self.auth_env is not None:
                raise ValueError("PROVIDER_GATEWAY_ENDPOINT_AND_AUTH_BELONG_TO_THE_CONTRACT")
            if self.max_classification is DataClassification.RESTRICTED:
                raise ValueError("PROVIDER_RESTRICTED_NEVER_RELEASED")
            return self
        if self.contract_path is not None:
            raise ValueError("PROVIDER_CONTRACT_PATH_ONLY_FOR_GATEWAY")
        if self.endpoint is None or private_http_url(self.endpoint) is None:
            raise ValueError("PROVIDER_ENDPOINT_MUST_BE_PRIVATE")
        return self

    @property
    def auth_ref(self) -> str | None:
        return f"secretref://env/{self.auth_env}" if self.auth_env else None

    @property
    def identity_root(self) -> str | None:
        """Where the served model file may lie for its digest to be derived."""
        return self.artifact_root or (str(Path(self.launch.model).parent) if self.launch is not None else None)

    @property
    def identity_projector(self) -> str | None:
        return self.launch.projector if self.launch is not None else self.projector

    def admits_project(self, project_id: str) -> bool:
        return "*" in self.project_ids or project_id in self.project_ids


class ProvidersSetup(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = SETUP_SCHEMA
    revision: int = Field(default=0, ge=0)
    providers: tuple[ProviderSettings, ...] = Field(default=(), max_length=32)

    @field_validator("schema_version")
    @classmethod
    def schema_supported(cls, value: str) -> str:
        if value != SETUP_SCHEMA:
            raise ValueError("PROVIDERS_SETUP_SCHEMA_INVALID")
        return value

    @model_validator(mode="after")
    def unique(self) -> ProvidersSetup:
        ids = [item.provider_id for item in self.providers]
        if len(ids) != len(set(ids)):
            raise ValueError("PROVIDER_ID_DUPLICATE")
        return self

    def get(self, provider_id: str) -> ProviderSettings | None:
        return next((item for item in self.providers if item.provider_id == provider_id), None)


def _strings(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [s for key, item in value.items() for s in (str(key), *_strings(item))]
    if isinstance(value, list | tuple):
        return [s for item in value for s in _strings(item)]
    return [value] if isinstance(value, str) else []


def _closed_code(exc: ValidationError) -> str:
    codes = re.findall(r"PROVIDERS?_[A-Z_]+", str(exc))
    return codes[0] if codes else "PROVIDER_SETTINGS_INVALID"


def parse_settings(document: dict[str, Any]) -> ProviderSettings:
    if any(looks_like_secret(text) for text in _strings(document)):
        raise SetupError("PROVIDER_SETTINGS_CONTAIN_KEY_VALUE")
    if document.get("provider_id") == SESSION_PROVIDER_ID:
        raise SetupError("PROVIDER_ID_RESERVED")
    try:
        settings = ProviderSettings.model_validate(document)
    except ValidationError as exc:
        raise SetupError(_closed_code(exc)) from None
    _refuse_unusable_endpoint(settings)
    return settings


def _refuse_unusable_endpoint(settings: ProviderSettings) -> None:
    """A direct connection is only ever called on this computer, so another address is refused before it is saved.

    A stored setup that already has one still loads; it can be read, changed to a local address or removed.
    """
    if settings.endpoint is None or loopback_endpoint(settings.endpoint) is not None:
        return
    here = is_private_host(httpx.URL(settings.endpoint).host, allow_lan=False)
    raise SetupError("PROVIDER_ENDPOINT_NOT_A_LOCAL_BASE" if here else "PROVIDER_ENDPOINT_ON_ANOTHER_COMPUTER")


class ProvidersSetupStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> ProvidersSetup:
        """The persisted setup; a missing file is an empty setup, anything unreadable fails closed."""
        try:
            info = os.lstat(self.path)
        except FileNotFoundError:
            return ProvidersSetup()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SETUP_BYTES:
            raise SetupError("PROVIDERS_SETUP_INVALID", 503)
        try:
            document = json.loads(self.path.read_bytes())
            if not isinstance(document, dict) or any(looks_like_secret(text) for text in _strings(document)):
                raise ValueError("PROVIDERS_SETUP_INVALID")
            return ProvidersSetup.model_validate(document)
        except (OSError, UnicodeDecodeError, ValueError):
            raise SetupError("PROVIDERS_SETUP_INVALID", 503) from None

    def update(self, expected_revision: int, change: Callable[[ProvidersSetup], ProvidersSetup]) -> ProvidersSetup:
        """Reload, check the revision, apply ``change`` and persist atomically as one locked transaction."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with store_lock(self.path):
            current = self.load()
            if current.revision != expected_revision:
                raise SetupError("PROVIDERS_SETUP_REVISION_CONFLICT", 409)
            changed = change(current)
            updated = ProvidersSetup(revision=current.revision + 1, providers=changed.providers)
            atomic_write_json(self.path, updated.model_dump(mode="json"))
            return updated


def upsert(setup: ProvidersSetup, settings: ProviderSettings) -> ProvidersSetup:
    others = tuple(item for item in setup.providers if item.provider_id != settings.provider_id)
    return setup.model_copy(update={"providers": (*others, settings)})


def set_enabled(setup: ProvidersSetup, provider_id: str, enabled: bool) -> ProvidersSetup:
    current = setup.get(provider_id)
    if current is None:
        raise SetupError("PROVIDER_NOT_CONFIGURED", 404)
    if enabled:
        _refuse_unusable_endpoint(current)
    return upsert(setup, current.model_copy(update={"enabled": enabled}))


def remove(setup: ProvidersSetup, provider_id: str) -> ProvidersSetup:
    if setup.get(provider_id) is None:
        raise SetupError("PROVIDER_NOT_CONFIGURED", 404)
    return setup.model_copy(update={"providers": tuple(p for p in setup.providers if p.provider_id != provider_id)})
