# SPDX-License-Identifier: AGPL-3.0-only
"""What still needs a provider entry, so that it is not removed under a running call or an authorization."""
from __future__ import annotations

from typing import Any

from pados.config import Settings
from pados.providers.diagnostics import ProviderDiagnostics
from pados.providers.setup import GATEWAY_KIND, ProviderSettings
from pados.runtime_plane.capacity import reservation_book
from pados.runtime_plane.lifecycle import RUNNING, STARTING, RuntimeLifecycle


def _authorized(diagnostics: ProviderDiagnostics, item: ProviderSettings) -> list[str]:
    _, nodes = diagnostics.registrations()
    if item.kind == GATEWAY_KIND:
        prefix = f"{GATEWAY_KIND}/{item.provider_id}/"
        return sorted({ref for node in nodes if node.authorized for ref in node.allowed_models if ref.startswith(prefix)})
    address = (item.endpoint or "").rstrip("/")
    return sorted({ref for node in nodes if node.authorized and node.endpoint.rstrip("/") == address
                   for ref in node.allowed_models if ref.startswith(f"{item.kind}/")})


def provider_uses(settings: Settings, diagnostics: ProviderDiagnostics, item: ProviderSettings) -> list[dict[str, Any]]:
    """Each use with the command that ends it. Empty: the entry can be removed."""
    uses: list[dict[str, Any]] = [
        {"kind": "AUTHORIZED_MODEL", "name": ref, "command": f"pados model revoke {ref}"}
        for ref in _authorized(diagnostics, item)]
    if RuntimeLifecycle(settings).status(item)["state"] in (RUNNING, STARTING):
        uses.append({"kind": "STARTED_RUNTIME", "name": item.provider_id,
                     "command": f"pados runtime stop {item.provider_id}"})
    uses += [{"kind": "CALL", "name": ticket.model, "command": None}
             for ticket in reservation_book(settings).snapshot() if ticket.provider_id == item.provider_id]
    return uses
