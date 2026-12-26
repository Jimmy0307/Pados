# SPDX-License-Identifier: AGPL-3.0-only
"""Which model on which configured runtime a call asks for, and the closed refusal both checks and callers use.

A selection names; it never permits. ``resolve_bound_execution`` applies every check to whatever is selected.
"""
from __future__ import annotations

import threading
from collections.abc import Iterable
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from pados.config import Settings
from pados.local_intelligence.declared_identity import declare_identity
from pados.local_intelligence.live import LiveLocalState
from pados.local_intelligence.runtimes import RuntimeEndpoint, describe_runtime
from pados.providers.setup import LOCAL_KINDS, ProviderSettings, ProvidersSetup

_MAX_REASONS = 32
PROVIDER_NOT_LOCAL = "PROVIDER_NOT_LOCAL"
PROVIDER_NOT_CONFIGURED = "PROVIDER_NOT_CONFIGURED"
PROVIDER_NOT_UNIQUE = "PROVIDER_NOT_UNIQUE"  # two entries of one kind: the settings do not say which one is meant
_LIVE_STATES: dict[tuple[str, ...], LiveLocalState] = {}
_LIVE_LOCK = threading.Lock()


@dataclass(frozen=True)
class ExecutionRefusal:
    code: str
    reasons: tuple[str, ...] = ()


class ExecutionBindingRefused(Exception):  # noqa: N818 - a refusal, not an internal error
    def __init__(self, refusal: ExecutionRefusal) -> None:
        super().__init__(refusal.code if not refusal.reasons else f"{refusal.code}:{','.join(refusal.reasons)}")
        self.refusal = refusal


def refuse(code: str, reasons: Iterable[str] = ()) -> ExecutionBindingRefused:
    return ExecutionBindingRefused(ExecutionRefusal(code, tuple(dict.fromkeys(reasons))[:_MAX_REASONS]))


def record_endpoint(url: str) -> str:
    """scheme://host:port only: credentials, paths and queries are never recorded."""
    parsed = urlsplit(url)
    try:
        port = parsed.port
    except ValueError:
        port = None
    host = parsed.hostname or "invalid"
    host = f"[{host}]" if ":" in host else host
    scheme = parsed.scheme if parsed.scheme in {"http", "https"} else "invalid"
    return f"{scheme}://{host}" + (f":{port}" if port else "")


@dataclass(frozen=True)
class RuntimeSelection:
    """Which model on which configured runtime a call asks for. It selects only; every check still applies."""

    family: str
    artifact_ref: str
    endpoint: str
    timeout_seconds: int
    artifact_root: str | None = None
    declared_context: int | None = None  # the owner's statement about a runtime that reports no context window
    model_ref: str | None = None  # the exact measured artifact, when the caller already knows it
    provider_id: str = "ollama-local"
    auth_ref: str | None = None
    per_provider: int = 1  # the owner's limit of calls at the same time
    projector: str | None = None  # the model's file for pictures; part of its digest


def selection_of(item: ProviderSettings, model: str, *, timeout_seconds: int,
                 model_ref: str | None = None) -> RuntimeSelection:
    """The selection of one model behind one configured local provider."""
    if item.kind not in LOCAL_KINDS or item.endpoint is None:
        raise refuse(PROVIDER_NOT_LOCAL, (item.provider_id,))
    return RuntimeSelection(item.kind, model, item.endpoint, timeout_seconds, artifact_root=item.identity_root,
                            declared_context=item.context_window, model_ref=model_ref, provider_id=item.provider_id,
                            auth_ref=item.auth_ref, per_provider=item.limits.max_concurrent_calls,
                            projector=item.identity_projector)


def default_selection(settings: Settings, setup: ProvidersSetup) -> RuntimeSelection:
    """The chat model the settings name. Ollama's address is a setting; any other runtime is the one provider entry of
    that kind."""
    family, timeout = settings.chat_provider.strip().casefold(), settings.local_inference_timeout_seconds
    entries = [item for item in setup.providers if item.kind == family]
    if family == "ollama":
        address = record_endpoint(settings.ollama_base_url)
        own = next((i for i in entries if i.endpoint and record_endpoint(i.endpoint) == address), None)
        base = RuntimeSelection(family, settings.chat_model, settings.ollama_base_url, timeout)
        return base if own is None else replace(base, provider_id=own.provider_id,
                                                per_provider=own.limits.max_concurrent_calls)
    if family not in LOCAL_KINDS:  # nothing can be measured for it; the profile lookup says so
        return RuntimeSelection(family, settings.chat_model, settings.ollama_base_url, timeout)
    enabled = [item for item in entries if item.enabled]
    if len(enabled) != 1:
        raise refuse(PROVIDER_NOT_UNIQUE if enabled else PROVIDER_NOT_CONFIGURED, (family,))
    return selection_of(enabled[0], settings.chat_model, timeout_seconds=timeout)


def live_state(selection: RuntimeSelection) -> LiveLocalState:
    """One shared observer per endpoint (it re-observes on its own bounded refresh interval)."""
    endpoints = (RuntimeEndpoint(runtime_id="selected-runtime", runtime_type=selection.family,
                                 endpoint=selection.endpoint, artifact_root=selection.artifact_root,
                                 projector=selection.projector),)
    key = (*(item.model_dump_json() for item in endpoints), str(selection.declared_context))
    with _LIVE_LOCK:
        if key not in _LIVE_STATES:
            context = selection.declared_context
            _LIVE_STATES[key] = LiveLocalState.local(
                endpoints, describe=lambda target, now: declare_identity(describe_runtime(target, now=now), context))
        return _LIVE_STATES[key]


def look_again(seconds: float) -> None:
    """For an answer about what is loaded and free NOW: no observation older than this is used for it."""
    with _LIVE_LOCK:
        states = list(_LIVE_STATES.values())
    for state in states:
        state.look_again_after(seconds)
