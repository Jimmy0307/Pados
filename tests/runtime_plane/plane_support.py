# SPDX-License-Identifier: AGPL-3.0-only
"""A call plan and a reservation book over the loopback stand-in. The plan is what ``ModelPlanner`` returns after its
checks; the checks themselves are tested in test_plan.py and tests/local_intelligence."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from pados.enterprise.classification import DataClassification
from pados.providers.execution_binding import BoundExecution, ExecutionIntent
from pados.providers.selection import RuntimeSelection
from pados.providers.setup import ProviderSettings
from pados.resources.capability_profile import ExecutionConfig, ReasoningMode
from pados.runtime_plane.plan import CallPlan
from pados.runtime_plane.reservations import Limits, ReservationBook
from tests.runtime_plane.fake_runtime import FakeRuntime

CONFIG = ExecutionConfig(context_window=8192, reasoning_mode=ReasoningMode.DISABLED, temperature=0.0, seed=42,
                         max_output_tokens=768)


def plan_for(runtime: FakeRuntime, *, provider_id: str = "ollama-local", kind: str = "ollama", timeout: int = 20,
             window: int = 8192, output: int = 768) -> CallPlan:
    digest = f"sha256:{runtime.digest}"
    ref = f"{kind}/{runtime.model}@{digest}"
    item = ProviderSettings(provider_id=provider_id, kind=kind, enabled=True, endpoint=runtime.url,  # type: ignore[arg-type]
                            project_ids=("*",), max_classification=DataClassification.INTERNAL,
                            context_window=8192 if kind == "openai_compatible" else None)
    selection = RuntimeSelection(kind, runtime.model, runtime.url, timeout, provider_id=provider_id, model_ref=ref,
                                 declared_context=item.context_window)
    values: dict[str, Any] = {name: "x" for name in (
        "profile_id", "runtime_version", "device_profile_id", "binding_hash", "requirement_hash", "config_hash")}
    bound = BoundExecution(intent=ExecutionIntent.TEXT_CHAT, model_ref=ref, manifest_digest=digest,
                           runtime_ref=runtime.model, execution=CONFIG, endpoint=runtime.url, timeout_seconds=timeout,
                           selection=selection, **values)
    return CallPlan(item, runtime.model, ref, window, output, DataClassification.INTERNAL, bound=bound)


def book_in(folder: Path, **limits: Any) -> ReservationBook:
    return ReservationBook(folder / "reservations.json", Limits(**limits), exclusive=lambda: False)
