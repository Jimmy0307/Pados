# SPDX-License-Identifier: AGPL-3.0-only
"""A generic OpenAI-compatible server under a measured configuration whose window the owner states.

``OpenAICompatibleBackend`` refuses a measured configuration because such a server cannot confirm its context window.
Here the owner's statement stands in for the confirmation (see ``pados.local_intelligence.declared_identity``); it must
equal the measured window, and the evidence says ``OWNER_DECLARED``.
"""
from __future__ import annotations

from typing import Any

from pados.compute_node.backends import (
    BackendError,
    BackendOutput,
    DiscoveredModel,
    OpenAICompatibleBackend,
    pictures_of,
    safe_detail,
    schema_sha256,
)
from pados.compute_node.line_stream import CancelToken
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.streaming import StreamRequest, stream_chat
from pados.enterprise.key_store import ProviderKeyResolver
from pados.providers.execution_binding import BoundExecution
from pados.resources.capability_profile import ExecutionConfig


class DeclaredBackend:
    def __init__(self, bound: BoundExecution) -> None:
        assert bound.selection is not None
        self.backend_id, self.kind = "pados-chat", bound.selection.family
        self._bound, self._selection = bound, bound.selection
        self._listing = OpenAICompatibleBackend(self.backend_id, bound.endpoint)

    def health(self) -> bool:
        return self._listing.health()

    def discover(self) -> list[DiscoveredModel]:
        return self._listing.discover()

    def run(self, capability: NodeCapability, backend_model: str, item: dict[str, Any], *, max_output_tokens: int,
            timeout_seconds: float, execution: ExecutionConfig | None = None) -> BackendOutput:
        if capability is not NodeCapability.LOCAL_INFERENCE:
            raise BackendError("CAPABILITY_UNSUPPORTED")
        if execution is None:
            raise BackendError("EXECUTION_CONFIG_REQUIRED")
        chosen, schema, credential = self._selection, item.get("response_schema"), None
        if chosen.auth_ref is not None and (
                credential := ProviderKeyResolver(self._bound.endpoint).resolve(chosen.auth_ref)) is None:
            raise BackendError("PROVIDER_KEY_NOT_SET")
        result = stream_chat(StreamRequest(
            family=self.kind, endpoint=self._bound.endpoint, model=backend_model, messages=item["messages"],
            execution=execution, timeout_seconds=timeout_seconds, credential=credential,
            declared_context=chosen.declared_context, schema=schema, pictures=pictures_of(item)), cancel=CancelToken(), on_text=lambda _: None)
        counts = {name: value for name, value in (("prompt_eval_count", result.input_tokens),
                                                  ("eval_count", result.output_tokens)) if value is not None}
        if result.finish == "length":
            raise BackendError("OUTPUT_TRUNCATED", safe_detail({"done_reason": "length", **counts}))
        runtime: dict[str, Any] = {
            "backend": self.kind, "backend_model": backend_model, "done_reason": result.finish, **counts,
            "execution_requested": execution.model_dump(mode="json"), "context_basis": result.context_basis}
        if schema is not None:
            runtime["response_schema_sha256"] = schema_sha256(schema)
        return BackendOutput(result.content, runtime)
