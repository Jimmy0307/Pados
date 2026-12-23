# SPDX-License-Identifier: AGPL-3.0-only
"""Which model answers a governed call: the one the settings name, or another one that a person authorized as well.

Another model is taken in two cases only: an exclusive session holds the machine and its model is authorized for this
project, or the first model could not answer at all. A refusal of policy never leads to another model. Every other
model passes the same measured execution binding for the same intent, project and classification, runs on this
computer, and is named in the evidence of the job with the reason. A gateway is never taken here.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from pados.config import Settings
from pados.exclusive_inference.live import running_model
from pados.providers import execution_binding
from pados.providers.execution_binding import BoundExecution, ExecutionBindingRefused, ExecutionIntent
from pados.providers.setup import SESSION_PROVIDER_ID, SetupError
from pados.runtime_plane.plan import ModelPlanner

SESSION_CHOICE = "EXCLUSIVE_SESSION_RUNNING"
NOT_ANSWERING = frozenset({"LIVE_BINDING_REFUSED"})  # the runtime or the model is not there; nothing else is a reason


@dataclass(frozen=True)
class GovernedChoice:
    bound: BoundExecution
    alternatives: Callable[[BoundExecution], Iterable[BoundExecution]] | None = None
    fallback_from: Mapping[str, Any] | None = None
    chosen_by: str | None = None


def _others(settings: Settings, intent: ExecutionIntent, project_id: str) -> list[BoundExecution]:
    try:
        return ModelPlanner(settings).local_bindings(intent, project_id=project_id)
    except (ExecutionBindingRefused, SetupError):
        return []


def choose(settings: Settings, intent: ExecutionIntent, project_id: str) -> GovernedChoice:
    """Raises ``ExecutionBindingRefused`` of the configured model when no other one may answer."""
    def others(failed: BoundExecution) -> list[BoundExecution]:
        """Only models that were measured with the same form of output: the caller already prepared that form."""
        return [item for item in _others(settings, intent, project_id) if item.model_ref != failed.model_ref
                and item.execution.output_constraint is failed.execution.output_constraint]

    if running_model() is not None:
        served = next((item for item in _others(settings, intent, project_id)
                       if item.selection is not None and item.selection.provider_id == SESSION_PROVIDER_ID), None)
        if served is not None:
            return GovernedChoice(served, chosen_by=SESSION_CHOICE)
    try:
        bound = execution_binding.resolve_bound_execution(settings, intent, project_id=project_id)
    except ExecutionBindingRefused as exc:
        if exc.refusal.code not in NOT_ANSWERING:
            raise
        other = next(iter(_others(settings, intent, project_id)), None)
        if other is None:
            raise
        return GovernedChoice(other, fallback_from={
            "model": settings.chat_model, "model_ref": None, "code": exc.refusal.code})
    return GovernedChoice(bound, alternatives=others)
