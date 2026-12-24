# SPDX-License-Identifier: AGPL-3.0-only
"""Node-side configuration (``pados.compute-node.config.v1``)."""
from __future__ import annotations

import ipaddress
import platform as host_platform
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pados.compute_node.manifest import NodeCapability, NodeLimits
from pados.enterprise.classification import DataClassification
from pados.enterprise.compute import Accelerator, NodePlatform, ResourceClass
from pados.enterprise.secrets import is_secret_ref

NODE_CONFIG_SCHEMA = "pados.compute-node.config.v1"


class BackendConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    backend_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,39}$")
    kind: str = Field(pattern=r"^(deterministic|openai_compatible|llama_cpp|llama_cpp_native|mlx_openai_compatible|ollama|enterprise_gateway)$")
    endpoint: str | None = None
    credential_ref: str | None = None
    # Operator-configured directory of model files whose digest PADOS derives from the bytes (only for runtimes that
    # report a model path but no digest, i.e. ``llama_cpp_native``). Read-only; absolute.
    artifact_root: str | None = Field(default=None, max_length=400)
    # Ask Ollama for the declared ``context_limit_tokens`` when a job binds no measured configuration; without it the
    # server's own default holds, and it cuts a longer text silently. ``pados node init`` switches it on.
    request_context: bool = False
    # ``enterprise_gateway`` only: the PRIVATE gateway contract file (absolute; pados.compute_node.gateway_contract).
    # The gateway's base URL and auth reference live there, never here; ``endpoint`` stays unset for this kind.
    contract_path: str | None = Field(default=None, max_length=400)

    @field_validator("endpoint")
    @classmethod
    def private_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        validated = private_http_url(value)
        if validated is None:
            raise ValueError("BACKEND_ENDPOINT_MUST_BE_PRIVATE_WITHOUT_CREDENTIALS")
        return validated  # the client is built from this parsed form, not the raw string

    @field_validator("credential_ref")
    @classmethod
    def secret_ref(cls, value: str | None) -> str | None:
        if value is not None and not is_secret_ref(value):
            raise ValueError("SECRET_REFERENCE_REQUIRED")
        return value

    @model_validator(mode="after")
    def artifact_root_scope(self) -> BackendConfig:
        if self.request_context and self.kind != "ollama":
            raise ValueError("REQUEST_CONTEXT_ONLY_FOR_OLLAMA")
        if self.artifact_root is not None:
            if self.kind != "llama_cpp_native":
                raise ValueError("ARTIFACT_ROOT_UNSUPPORTED_FOR_BACKEND_KIND")
            if "\x00" in self.artifact_root or not Path(self.artifact_root).is_absolute():
                raise ValueError("ARTIFACT_ROOT_MUST_BE_ABSOLUTE")
        if self.kind == "enterprise_gateway":
            if self.contract_path is None or "\x00" in self.contract_path or not Path(self.contract_path).is_absolute():
                raise ValueError("GATEWAY_CONTRACT_PATH_MUST_BE_ABSOLUTE")
            if self.endpoint is not None or self.credential_ref is not None:
                raise ValueError("GATEWAY_ENDPOINT_AND_AUTH_BELONG_TO_THE_CONTRACT")
        elif self.contract_path is not None:
            raise ValueError("CONTRACT_PATH_ONLY_FOR_ENTERPRISE_GATEWAY")
        return self


class ModelConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    backend_id: str
    backend_model: str = Field(min_length=1, max_length=160)
    family: str
    version: str
    quantization: str | None = None
    context_limit_tokens: int = Field(ge=1)
    tasks: tuple[NodeCapability, ...] = Field(min_length=1)
    resource_class: ResourceClass
    privacy_class: DataClassification
    digest: str | None = None
    aliases: tuple[str, ...] = ()


class NodeConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = NODE_CONFIG_SCHEMA
    node_name: str = Field(min_length=1, max_length=80)
    bind_host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    allow_lan: bool = False
    # An overlay network (Tailscale, 100.64.0.0/10) is not a LAN range: it is admitted only when named here.
    allow_overlay: bool = False
    # PEM files written by ``pados node init``; required for every address except this computer itself.
    tls_certificate: Path | None = None
    tls_private_key: Path | None = None
    advertised_endpoint: str | None = None
    state_dir: Path
    credential_ref: str
    privacy_class: DataClassification = DataClassification.INTERNAL
    resource_class: ResourceClass = ResourceClass.CPU_LIGHT
    accelerators: tuple[Accelerator, ...] = (Accelerator.CPU,)
    capabilities: tuple[NodeCapability, ...] = Field(min_length=1)
    limits: NodeLimits = Field(default_factory=NodeLimits)
    # An answer nobody confirmed is deleted after this time. The home computer waits at most an hour for a device.
    answer_seconds: float = Field(default=3600, ge=60, le=86_400)
    backends: tuple[BackendConfig, ...] = Field(min_length=1)
    models: tuple[ModelConfig, ...] = Field(min_length=1)

    @field_validator("schema_version")
    @classmethod
    def schema_supported(cls, value: str) -> str:
        if value != NODE_CONFIG_SCHEMA:
            raise ValueError("NODE_CONFIG_SCHEMA_INVALID")
        return value

    @field_validator("credential_ref")
    @classmethod
    def credential(cls, value: str) -> str:
        if not is_secret_ref(value):
            raise ValueError("SECRET_REFERENCE_REQUIRED")
        return value

    @property
    def endpoint(self) -> str:
        host = f"[{self.bind_host}]" if ":" in self.bind_host else self.bind_host
        return self.advertised_endpoint or f"{'https' if self.tls_certificate else 'http'}://{host}:{self.port}"

    @model_validator(mode="after")
    def tls_pair(self) -> NodeConfig:
        if (self.tls_certificate is None) != (self.tls_private_key is None):
            raise ValueError("NODE_TLS_CERTIFICATE_AND_KEY_REQUIRED")
        return self


# Explicit allowlist (RFC 1918, link-local, IPv6 ULA and link-local). ``ipaddress.is_private``
# is not used: it also admits 6to4/Teredo/NAT64 transition prefixes that embed public IPv4
# addresses, plus reserved/broadcast/benchmark ranges, and its membership differs across
# CPython patch releases. IPv4-mapped addresses are normalized only after the LAN opt-in check.
# The non-routable RFC 5737 / RFC 3849 documentation ranges stay accepted: shipped example
# registries use them as LAN placeholders.
_LAN_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "fc00::/7", "fe80::/10",
    "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32",
))


# RFC 6598 shared address space, used by Tailscale. Carriers use it too, so it is never admitted by default.
_OVERLAY_NETWORK = ipaddress.ip_network("100.64.0.0/10")


def is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_private_host(host: str, *, allow_lan: bool, allow_overlay: bool = False) -> bool:
    """Plain loopback always; mapped IPv4 and LAN ranges require ``allow_lan``.
    Wildcard binds and public addresses are refused: V1 is never exposed to the Internet."""
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        if not allow_lan:
            return False
        address = address.ipv4_mapped
    if address.is_unspecified:
        return False
    if address.is_loopback:
        return True
    if allow_overlay and address.version == 4 and address in _OVERLAY_NETWORK:
        return True
    if not allow_lan:
        return False
    return any(address.version == net.version and address in net for net in _LAN_NETWORKS)


def private_http_url(value: str, *, allow_overlay: bool = False) -> str | None:
    """Parse ``value`` the way the HTTP client will and return it only if it is a private
    http(s) base URL: no userinfo, query or fragment, a valid optional port, and a host on the
    private allowlist. ``None`` means refused."""
    try:
        url = httpx.URL(value)
        port = url.port
    except (httpx.InvalidURL, TypeError, ValueError):
        return None
    if url.scheme not in {"http", "https"} or url.userinfo or url.query or url.fragment or not url.host:
        return None
    if port is not None and not 1 <= port <= 65_535:
        return None
    if not is_private_host(url.host, allow_lan=True, allow_overlay=allow_overlay):
        return None
    return str(url)


def validate_bind(config: NodeConfig) -> None:
    if not is_private_host(config.bind_host, allow_lan=config.allow_lan, allow_overlay=config.allow_overlay):
        raise PermissionError("NODE_BIND_HOST_NOT_PRIVATE")
    if config.tls_certificate is None and not is_loopback_host(config.bind_host):
        # The node credential and the work itself would cross the network in clear text.
        raise PermissionError("NODE_TLS_REQUIRED_OFF_LOOPBACK")


def detect_platform() -> tuple[NodePlatform, str]:
    system = host_platform.system().lower()
    mapped = {"windows": NodePlatform.WINDOWS, "darwin": NodePlatform.MACOS}.get(system, NodePlatform.LINUX)
    return mapped, (host_platform.machine() or "unknown").lower()
