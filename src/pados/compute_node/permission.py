# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a device may have one piece of work, asked again every time.

``still_allowed`` is the only place that answers this. It is called before every send (also a repeated one and one
after a lost connection), at every look at a running job, and before an answer is accepted. It keeps nothing: the list
of devices, the owner's rule, the approval and the level of the work are read again each time. Whatever can not be read
counts as not allowed; ``RecordsAway`` says that the database did not answer and may do so soon. It only takes away: whether the work may start at all is decided by the approval and the router.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import ValidationError

from pados.compute_node.approval_notice import NOT_COVERED, ApprovedDevices, TargetMode
from pados.compute_node.device_registry import devices_only, load_registry, registry_path
from pados.compute_node.failures import NotAllowed, RecordsAway
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.registry import NodeRegistration, NodeRegistry
from pados.compute_node.targets import RuleStore, why_not
from pados.config import Settings
from pados.operability.database_away import database_is_away
from pados.enterprise.classification import DataClassification

EXCLUDED_BY_RULE = "DEVICE_EXCLUDED_BY_RULE"
LEVEL_REFUSED = "DEVICE_NOT_ALLOWED_FOR_THIS_CLASSIFICATION"
UNREADABLE = "DEVICE_PERMISSION_UNREADABLE"
_READS = 3  # a file that is replaced at this moment can not be opened for an instant on Windows
_PAUSE_SECONDS = 0.05


@dataclass(frozen=True)
class Standing:
    """What the caller's own records say now: the strictest level of the work and what its approval covers."""

    level: DataClassification
    approved: ApprovedDevices
    refusal: str | None = None  # why the approval no longer stands


@dataclass(frozen=True)
class SendPermission:
    settings: Settings
    project_id: str
    level: DataClassification  # what the work is sent as; part of the request and therefore fixed
    standing: Callable[[], Standing]
    request_id: str | None = None  # the work request whose own rule beats the project's
    routed: TargetMode | None = None  # the rule under which a device was chosen
    capability: NodeCapability = NodeCapability.LOCAL_INFERENCE
    unconditional: bool = False  # nobody looks whether this computer could do the work itself

    def _registry(self) -> NodeRegistry:
        for left in reversed(range(_READS)):
            try:
                return load_registry(registry_path(self.settings))
            except (OSError, ValueError, ValidationError):
                if left:
                    time.sleep(_PAUSE_SECONDS)
        raise NotAllowed(UNREADABLE)

    def _current(self) -> Standing:
        try:
            return self.standing()
        except RecordsAway:
            raise
        except Exception as exc:  # noqa: BLE001 - records that cannot be read allow nothing
            raise (RecordsAway() if database_is_away(exc) else NotAllowed(UNREADABLE)) from None

    def still_allowed(self, node_id: str, *, used: NodeRegistration | None = None,
                      model_id: str | None = None) -> NodeRegistry:
        """The list of devices as it is now, with this device alone; raises ``NotAllowed``.

        ``used`` and ``model_id`` are what a call in progress was started with: they must still be the same."""
        registry = devices_only(self._registry(), node_id)
        node = next(iter(registry.nodes), None)
        if node is None:
            raise NotAllowed("DEVICE_NOT_REGISTERED")
        refused = (why_not(node, self.project_id, self.capability) or _changed(node, used, model_id)
                   or self._rule_refusal(registry, node) or self._standing_refusal(node))
        if refused is not None:
            raise NotAllowed(refused)
        return registry

    def _rule_refusal(self, registry: NodeRegistry, node: NodeRegistration) -> str | None:
        rule = RuleStore(registry.state_dir).rule(self.project_id, self.request_id)
        if rule.mode is TargetMode.LOCAL_ONLY or rule.node_id not in {None, node.node_id}:
            return EXCLUDED_BY_RULE
        # "This computer first" is narrower than the rule this device was chosen under: the router has to choose again.
        narrowed = rule.mode is TargetMode.LOCAL_FIRST and self.routed not in {None, TargetMode.LOCAL_FIRST}
        return EXCLUDED_BY_RULE if narrowed else None

    def _standing_refusal(self, node: NodeRegistration) -> str | None:
        now = self._current()
        if now.refusal is not None:
            return now.refusal
        if not node.max_classification.permits(now.level) or not self.level.permits(now.level):
            return LEVEL_REFUSED
        # An approval for "if this computer has no ready model" covers only work whose router looked for one.
        return None if now.approved.covers(node, local_ready=self.unconditional) else NOT_COVERED


def _changed(node: NodeRegistration, used: NodeRegistration | None, model_id: str | None) -> str | None:
    if used is not None and (used.endpoint, used.tls_certificate, used.auth_ref) != (
            node.endpoint, node.tls_certificate, node.auth_ref):
        return "DEVICE_IDENTITY_CHANGED"
    return "DEVICE_MODEL_NOT_AUTHORIZED" if model_id is not None and model_id not in node.allowed_models else None
