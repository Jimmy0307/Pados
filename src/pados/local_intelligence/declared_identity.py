# SPDX-License-Identifier: AGPL-3.0-only
"""The identity of a model behind a generic OpenAI-compatible endpoint, which reports only a name.

Such a runtime reports no content digest, no version and no context window, so PADOS cannot prove which weights answer.
The owner's provider entry states the context window, and the identity is the digest of that STATEMENT: endpoint, model
name and window. It changes when any of them changes, so an old measurement and authorization stop applying. It does NOT
change when somebody serves other weights under the same name; whoever measures or authorizes such a model is told so
(``OWNER_DECLARED``). Runtimes that can do better (Ollama, llama.cpp native) never use this module.
"""
from __future__ import annotations

import hashlib
import json

from pados.local_intelligence.runtimes import LoadedModel, RuntimeDescriptor

DECLARED_FAMILIES = frozenset({"openai_compatible", "llama_cpp", "mlx_openai_compatible"})
OWNER_DECLARED = "OWNER_DECLARED"
CONTENT_DIGEST = "CONTENT_DIGEST"
UNREPORTED_VERSION = "0+unreported"  # the runtime states no version; this label says so and compares equal to itself


def identity_basis(family: str) -> str:
    return OWNER_DECLARED if family in DECLARED_FAMILIES else CONTENT_DIGEST


def _sha256(document: dict[str, object]) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def declared_layer(family: str, endpoint: str, model: str, context_window: int) -> str:
    return _sha256({"schema": "pados.declared-model.v1", "runtime_family": family, "endpoint": endpoint, "model": model,
                    "context_window": context_window})


def declared_digest(family: str, endpoint: str, model: str, context_window: int) -> str:
    return _sha256({"schema": "pados.declared-model-identity.v1",
                    "statement": declared_layer(family, endpoint, model, context_window)})


def declare_identity(descriptor: RuntimeDescriptor, context_window: int | None) -> RuntimeDescriptor:
    """The descriptor with the declared identity of each model; unchanged for a runtime that identifies its models, and
    without a digest (so nothing can bind) when the owner stated no context window."""
    if descriptor.runtime_type not in DECLARED_FAMILIES or context_window is None:
        return descriptor
    models = tuple(item.model_copy(update={"digest": declared_digest(
        descriptor.runtime_type, descriptor.endpoint, item.name, context_window)}) for item in descriptor.models)
    # The runtime cannot say what it holds in memory. PADOS never starts or stops it, so its models count as loaded.
    loaded = tuple(LoadedModel(name=item.name, context_length=context_window) for item in descriptor.models)
    return descriptor.model_copy(update={"models": models, "loaded_models": loaded, "version": UNREPORTED_VERSION})
