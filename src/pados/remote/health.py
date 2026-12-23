# SPDX-License-Identifier: AGPL-3.0-only
"""Readiness of the remote listener itself (component C07).

It is behind the same actor credential as every remote route: an open health endpoint would tell anyone on the overlay
that PADOS is there and what is wrong with it. The answer holds check names and codes only. A listener whose deployment
is refused, or whose socket is not the attested one, never gets here: it answers 503 with its violations, and
``GET /health/ready`` on the computer itself reports the rest.
"""
from __future__ import annotations

from pados import __version__
from pados.config import Settings
from pados.operability import health as contract
from pados.operability.health import CheckStatus, DependencyCheck, HealthReport
from pados.operations.service import system_health
from pados.remote.service import RemoteOperationsService

_probe = contract.SharedProbe()


def _optional(name: str, present: bool, reason: str) -> DependencyCheck:
    return DependencyCheck(name=name, required=False, status=CheckStatus.OK if present else CheckStatus.NOT_CONFIGURED,
                           reason=None if present else reason)


def remote_readiness(settings: Settings, service: RemoteOperationsService, *, connectivity: bool) -> HealthReport:
    """The databases are required, because every remote answer comes from them; the rest is optional."""
    assessment, latency, error = contract.bounded(lambda: system_health(settings), shared=_probe)
    system = contract.checks_from_system_health(assessment, product_required=True, latency_ms=latency, probe_error=error)
    databases = tuple(check for check in system if check.name in {"operational_database", "proof_database"})
    presence = service.step_up is not None and service.step_up.verifier is not None
    return contract.readiness("pados-remote", __version__, (
        DependencyCheck(name="remote_listener", required=True, status=CheckStatus.OK),  # it was attested for this request
        *databases,
        _optional("step_up_presence", presence, "APPROVAL_PRESENCE_NOT_CONFIGURED"),
        _optional("connectivity", connectivity, "CONNECTIVITY_NOT_CONFIGURED")))
