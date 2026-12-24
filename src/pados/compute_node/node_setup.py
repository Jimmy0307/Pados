# SPDX-License-Identifier: AGPL-3.0-only
"""Make this computer a device: its configuration, its certificate and the join code for the home computer.

``pados node init`` calls this. Nothing is opened to the network here: the address is this computer's own loopback
unless the owner names another one, and ``pados node serve`` is a separate step.
"""
from __future__ import annotations

import base64
import binascii
import contextlib
import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from pados.compute_node.artifacts import ArtifactStore, private_directory
from pados.compute_node.backends import (
    BackendError,
    DeterministicBackend,
    DiscoveredModel,
    OllamaBackend,
    OpenAICompatibleBackend,
)
from pados.compute_node.config import (
    NODE_CONFIG_SCHEMA,
    NodeConfig,
    is_private_host,
    private_http_url,
    validate_bind,
)
from pados.compute_node.credentials import (
    MIN_CREDENTIAL_CHARS,
    REF_PREFIX,
    NodeCredentialStore,
    new_credential,
)
from pados.compute_node.device_registry import DeviceError
from pados.compute_node.identity import load_or_create_identity
from pados.compute_node.join_window import JoinWindow
from pados.compute_node.manifest import ModelManifest
from pados.compute_node.transport import (
    CERTIFICATE_NAME,
    PRIVATE_KEY_NAME,
    NodeTls,
    certificate_fingerprint,
    create_certificate,
)
from pados.connectivity.storage import atomic_write_json
from pados.identity import fs_security

CONFIG_NAME = "node.json"
SELF_CREDENTIAL = "self"
CODE_PREFIX = "PADOS-DEVICE-1."
MAX_CODE_CHARS = 2_000
MAX_MODELS = 32
CONTEXT_TOKENS = 8_192  # what a server serves without a setting is not reported; the owner can raise it in node.json
_EMBEDDING = re.compile(r"embed|bge-|e5-|minilm", re.IGNORECASE)
_DIGEST = re.compile(r"(?:sha256:)?[0-9a-f]{64}")


class JoinCode(BaseModel):
    """What the home computer needs to know. It holds the device's credential, so it is a secret."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    node_id: str = Field(pattern=r"^lcn-[a-f0-9]{20}$")
    name: str = Field(min_length=1, max_length=80)
    endpoint: str = Field(min_length=1, max_length=200)
    overlay: bool = False
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    credential: str = Field(min_length=MIN_CREDENTIAL_CHARS, max_length=200, repr=False)

    @field_validator("name")
    @classmethod
    def printable(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("DEVICE_NAME_INVALID")
        return value

    @model_validator(mode="after")
    def private_and_encrypted(self) -> JoinCode:
        if not self.endpoint.startswith("https://") or \
                private_http_url(self.endpoint, allow_overlay=self.overlay) is None:
            raise ValueError("DEVICE_ADDRESS_REFUSED")
        return self

    def encode(self) -> str:
        body = json.dumps(self.model_dump(mode="json"), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return CODE_PREFIX + base64.urlsafe_b64encode(body).decode("ascii").rstrip("=")


def decode_join_code(text: str) -> JoinCode:
    """Refuses with one code: the text may hold a credential, so nothing of it is ever repeated."""
    compact = "".join(text.split())
    if not compact.startswith(CODE_PREFIX) or len(compact) > MAX_CODE_CHARS:
        raise DeviceError("JOIN_CODE_INVALID")
    encoded = compact.removeprefix(CODE_PREFIX)
    try:
        document = json.loads(base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True))
        return JoinCode.model_validate(document)
    except (binascii.Error, ValueError):  # ValidationError, UnicodeDecodeError and JSON errors are ValueErrors
        raise DeviceError("JOIN_CODE_INVALID") from None


@dataclass(frozen=True)
class ModelServer:
    """An inference server on this computer. ``deterministic`` is a stand-in for trying the connection."""

    backend_id: str
    kind: str
    endpoint: str | None

    def discover(self) -> list[DiscoveredModel]:
        if self.endpoint is None:
            return DeterministicBackend(self.backend_id).discover()
        if self.kind == "ollama":
            return OllamaBackend(self.backend_id, self.endpoint).discover()
        return OpenAICompatibleBackend(self.backend_id, self.endpoint, kind=self.kind).discover()


TEST_SERVER = ModelServer("deterministic", "deterministic", None)


@dataclass(frozen=True)
class NodePlan:
    name: str
    address: str
    port: int
    overlay: bool
    servers: tuple[ModelServer, ...]
    models: tuple[str, ...] = ()  # empty: every model the servers offer


def _model(server: ModelServer, found: DiscoveredModel) -> dict[str, Any] | None:
    """One ``ModelConfig``; ``None`` for a name the node protocol cannot carry."""
    # Only a full digest can be compared with what the server reports later; a short one pins nothing.
    digest = found.digest if found.digest and _DIGEST.fullmatch(found.digest) else None
    embedding = _EMBEDDING.search(found.backend_model) is not None
    entry = {"backend_id": server.backend_id, "backend_model": found.backend_model, "version": "unversioned",
             "family": (found.family or "unknown")[:80], "digest": digest, "quantization": found.quantization,
             "context_limit_tokens": CONTEXT_TOKENS, "tasks": ["EMBEDDING" if embedding else "LOCAL_INFERENCE"],
             "resource_class": "GPU" if server.endpoint else "CPU_LIGHT", "privacy_class": "INTERNAL"}
    try:
        ModelManifest.model_validate({
            **{key: value for key, value in entry.items() if key != "backend_id"}, "backend": server.backend_id,
            "model_id": ModelManifest.canonical(server.backend_id, found.backend_model, digest or "unversioned")})
    except ValidationError:
        return None
    return entry


def offered_models(plan: NodePlan) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for server in plan.servers:
        try:
            found = server.discover()
        except BackendError:
            continue
        entries += [entry for item in found if (entry := _model(server, item)) is not None]
    if plan.models:
        missing = set(plan.models) - {entry["backend_model"] for entry in entries}
        if missing:
            raise DeviceError("MODEL_NOT_FOUND_ON_THIS_COMPUTER")
        entries = [entry for entry in entries if entry["backend_model"] in plan.models]
    if not entries:
        raise DeviceError("NO_MODEL_SERVER_FOUND")
    return entries[:MAX_MODELS]


def _checked_address(plan: NodePlan) -> bool:
    """Whether the address needs the LAN switch. Names, wildcards and public addresses are refused."""
    if not is_private_host(plan.address, allow_lan=True, allow_overlay=plan.overlay):
        raise DeviceError("DEVICE_ADDRESS_REFUSED")
    return not is_private_host(plan.address, allow_lan=False, allow_overlay=plan.overlay)


def _configuration(plan: NodePlan, directory: Path, models: list[dict[str, Any]], *, lan: bool) -> dict[str, Any]:
    used = {entry["backend_id"] for entry in models}
    return {
        "schema_version": NODE_CONFIG_SCHEMA, "node_name": plan.name, "bind_host": plan.address, "port": plan.port,
        "allow_lan": lan, "allow_overlay": plan.overlay, "state_dir": str(directory / "state"),
        "credential_ref": f"secretref://pados-node/{SELF_CREDENTIAL}", "privacy_class": "INTERNAL",
        "resource_class": "GPU" if any(entry["resource_class"] == "GPU" for entry in models) else "CPU_LIGHT",
        "capabilities": sorted({task for entry in models for task in entry["tasks"]}),
        "limits": {"max_timeout_seconds": 1800, "default_timeout_seconds": 300, "max_output_tokens": 8192,
                   "max_input_chars": 200_000},
        "backends": [{"backend_id": server.backend_id, "kind": server.kind, "endpoint": server.endpoint,
                      **({"request_context": True} if server.kind == "ollama" else {})}
                     for server in plan.servers if server.backend_id in used],
        "models": models}


def _new_certificate(state: Path, address: str) -> NodeTls:
    generation = state / f"tls-{secrets.token_hex(4)}"  # new each time: an interrupted set-up can be run again
    fs_security.make_private_directory(generation)
    return create_certificate(generation, hosts=(address,))


def init_node(directory: Path, plan: NodePlan, *, now: Callable[[], str]) -> tuple[NodeConfig, JoinCode]:
    """Write the configuration, the certificate and the credential. An existing device is never overwritten."""
    path = directory / CONFIG_NAME
    if path.exists():
        raise DeviceError("DEVICE_ALREADY_SET_UP")
    lan = _checked_address(plan)
    models = offered_models(plan)
    state = directory / "state"
    private_directory(state)
    credential = new_credential()
    NodeCredentialStore(state).save(SELF_CREDENTIAL, credential)
    tls = _new_certificate(state, plan.address)
    config = NodeConfig.model_validate({**_configuration(plan, directory, models, lan=lan),
                                        "tls_certificate": str(tls.certificate), "tls_private_key": str(tls.private_key)})
    validate_bind(config)
    identity = load_or_create_identity(state, now=now())
    JoinWindow(state).open()
    atomic_write_json(path, config.model_dump(mode="json"))  # last: a device exists once this file does
    return config, JoinCode(node_id=identity.node_id, name=plan.name, endpoint=config.endpoint, overlay=plan.overlay,
                            fingerprint=tls.fingerprint, credential=credential)


def _existing(directory: Path) -> NodeConfig:
    path = directory / CONFIG_NAME
    if not path.is_file():
        raise DeviceError("DEVICE_NOT_SET_UP")
    return NodeConfig.model_validate(json.loads(path.read_text(encoding="utf-8")))


def rotate_node(directory: Path, *, now: Callable[[], str]) -> JoinCode:
    """A new credential and a new certificate for the device set up here; its id and its models stay.

    The credential changes first: from that moment the old code is refused, also by a running ``serve`` (it reads the
    credential for every request) and also if this function is interrupted. The stored answers were made for whoever
    had the old code, so they are deleted."""
    config = _existing(directory)
    if config.credential_ref != REF_PREFIX + SELF_CREDENTIAL or config.tls_certificate is None:
        raise DeviceError("DEVICE_NOT_SET_UP_BY_INIT")
    old = config.tls_certificate.parent
    NodeCredentialStore(config.state_dir).save(SELF_CREDENTIAL, new_credential())
    JoinWindow(config.state_dir).open()
    ArtifactStore(config.state_dir / "artifacts").delete_older_than(-1)
    tls = _new_certificate(config.state_dir, config.bind_host)
    changed = NodeConfig.model_validate({**config.model_dump(mode="json"), "tls_certificate": str(tls.certificate),
                                         "tls_private_key": str(tls.private_key)})
    atomic_write_json(directory / CONFIG_NAME, changed.model_dump(mode="json"))
    if old.parent == config.state_dir and old.name.startswith("tls-"):
        for name in (PRIVATE_KEY_NAME, CERTIFICATE_NAME):
            (old / name).unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            old.rmdir()
    return join_code(directory, now=now)


def join_code(directory: Path, *, now: Callable[[], str]) -> JoinCode:
    """The join code of the device set up here. The same one every time, until ``rotate_node``. While nobody has
    used it, showing it again gives it another hour (``join_window``)."""
    config = _existing(directory)
    credential = NodeCredentialStore(config.state_dir).read(SELF_CREDENTIAL)
    if credential is None or config.tls_certificate is None:
        raise DeviceError("DEVICE_NOT_SET_UP")
    if (window := JoinWindow(config.state_dir)).waiting:
        window.open()
    return JoinCode(node_id=load_or_create_identity(config.state_dir, now=now()).node_id, name=config.node_name,
                    endpoint=config.endpoint, overlay=config.allow_overlay, credential=credential,
                    fingerprint=certificate_fingerprint(config.tls_certificate.read_text(encoding="ascii")))
