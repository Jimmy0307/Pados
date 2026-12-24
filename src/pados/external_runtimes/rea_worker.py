# SPDX-License-Identifier: AGPL-3.0-only
"""The contained side of REA: the existing adapter, with REA as its child. See ``mcp_gateway.session_worker``."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pados.capability_loop.adapters.rea_mcp import ReaDiscoveryProvider  # noqa: E402
from pados.capability_loop.contracts import DiscoveryRequest  # noqa: E402
from pados.capability_loop.mcp_stdio import McpTransport  # noqa: E402
from pados.mcp_gateway.session_worker import client_for, main  # noqa: E402


def perform(work: dict[str, Any]) -> dict[str, Any]:
    seconds = float(work["timeout_seconds"]) / 4  # start, and at most three calls

    def transport() -> McpTransport:
        client = client_for(work["argv"])
        client.start(timeout_seconds=seconds)
        return client

    provider = ReaDiscoveryProvider(transport, timeout_seconds=seconds, expected_version=work["expected_version"])
    if work["operation"] == "HEALTH":
        return {"answer": provider.health().model_dump(mode="json")}
    request = DiscoveryRequest.model_validate(work["request"])
    return {"answer": provider.discover(request, target_path=work["target_path"]).model_dump(mode="json")}


if __name__ == "__main__":
    raise SystemExit(main(perform))
