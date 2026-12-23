# SPDX-License-Identifier: AGPL-3.0-only
"""Health of the optional projections (component C17): does each configured file load?

Configuration only. Nothing is contacted, so ``OK`` never means that a node, a machine or an enterprise service
answers; ``pados doctor`` probes those. A projection that is not configured degrades nothing, and a broken file never
blocks the core. The learning loop (component C12) is checked further: its files are read and verified
(``pados.operations.learning_health``). The report names the projection, never a path, a value or an exception text.

Herdr is not here: only its own integrator wiring may import it, and Mission Control shows its state.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping

from pados.compute_node.registry import NodeRegistry
from pados.config import Settings
from pados.connectivity.config import ConnectivityConfig
from pados.enterprise.status import load_registry
from pados.operations.learning_health import CHECKS as LEARNING_CHECKS
from pados.operations.learning_health import learning_checks
from pados.machines.inventory import InventoryStore
from pados.operability.health import CheckStatus, DependencyCheck
from pados.remote.config import RemoteConfig

_LOADERS: Mapping[str, tuple[str, Callable[[str], object]]] = {
    "enterprise_configuration": ("enterprise_config", load_registry),
    "compute_nodes_configuration": ("compute_nodes_config", NodeRegistry.load),
    "connectivity_configuration": ("connectivity_config", ConnectivityConfig.load),
    "machines_configuration": ("machines_config", lambda path: InventoryStore(path).load()),
    "remote_configuration": ("remote_config", RemoteConfig.load),
}


LOAD_TIMEOUT_S = 1.0  # small local files; one on a hanging network drive must not hold the readiness answer


def unanswered_checks(reason: str) -> tuple[DependencyCheck, ...]:
    """The checks when loading did not finish: degraded, never left out."""
    return tuple(DependencyCheck(name=name, required=False, status=CheckStatus.DEGRADED, reason=reason)
                 for name in (*_LOADERS, *LEARNING_CHECKS))


def optional_configuration_checks(settings: Settings) -> tuple[DependencyCheck, ...]:
    """One optional check per projection and learning store, always in the same order."""
    projections = (_check(name, str(getattr(settings, field)).strip(), load) for name, (field, load) in _LOADERS.items())
    return (*projections, *learning_checks(settings.learning_config))


def _check(name: str, path: str, load: Callable[[str], object]) -> DependencyCheck:
    if not path:
        return DependencyCheck(name=name, required=False, status=CheckStatus.NOT_CONFIGURED,
                               reason="PROJECTION_NOT_CONFIGURED")
    try:
        load(path)
    except Exception:  # noqa: BLE001 - every loader has its own error types; the health report carries only a code
        return DependencyCheck(name=name, required=False, status=CheckStatus.DEGRADED,
                               reason="PROJECTION_CONFIG_INVALID")
    return DependencyCheck(name=name, required=False, status=CheckStatus.OK)
