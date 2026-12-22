# SPDX-License-Identifier: AGPL-3.0-only
"""Which tier should do a piece of work: a tool, the small model, the large exclusive model, or an escalation.

Advice only. It reads the evaluations of ``evaluate`` and never a parameter count; the worker router, the approval and
the policy engine still decide what may run. Escalation always means "ask", never "send it to the cloud".
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pados.exclusive_inference.evaluate import EVALUATION_SCHEMA

MIN_PASS_RATE = 0.8
THIN_SAMPLE = 5  # below this many tasks in a category, the advice says so


class Tier(StrEnum):
    TOOL = "TOOL"
    SMALL_MODEL = "SMALL_MODEL"
    LARGE_MODEL_EXCLUSIVE = "LARGE_MODEL_EXCLUSIVE"
    ESCALATION_REQUEST = "ESCALATION_REQUEST"


@dataclass(frozen=True)
class Work:
    category: str  # a category of the quality tasks, e.g. "reasoning"
    deterministic_tool: str | None = None  # a registered tool that can do all of it
    interactive: bool = False  # someone is waiting: pausing programs and loading for minutes is not acceptable


@dataclass(frozen=True)
class Advice:
    tier: Tier
    reason: str
    thin_evidence: bool = False
    authority: str = "NONE"


def _rate(evaluation: Mapping[str, Any] | None, category: str) -> tuple[float, int] | None:
    if evaluation is None:
        return None
    if evaluation.get("schema") != EVALUATION_SCHEMA:
        raise ValueError("EVALUATION_SCHEMA_UNSUPPORTED")
    entry = evaluation["categories"].get(category)
    return None if entry is None or not entry["total"] else (entry["passed"] / entry["total"], int(entry["total"]))


def advise(work: Work, *, small: Mapping[str, Any] | None, large: Mapping[str, Any] | None) -> Advice:
    if work.deterministic_tool is not None:
        return Advice(Tier.TOOL, "DETERMINISTIC_TOOL_AVAILABLE")
    small_rate, large_rate = _rate(small, work.category), _rate(large, work.category)
    if small_rate is not None and small_rate[0] >= MIN_PASS_RATE:
        return Advice(Tier.SMALL_MODEL, "SMALL_MODEL_MEASURED_SUFFICIENT", small_rate[1] < THIN_SAMPLE)
    if large_rate is None:
        return Advice(Tier.ESCALATION_REQUEST, "NO_MEASURED_LOCAL_MODEL" if small_rate is None
                      else "SMALL_MODEL_INSUFFICIENT_LARGE_NOT_MEASURED")
    thin = large_rate[1] < THIN_SAMPLE
    if large_rate[0] < MIN_PASS_RATE:
        return Advice(Tier.ESCALATION_REQUEST, "NO_LOCAL_MODEL_MEASURED_SUFFICIENT", thin)
    if work.interactive:
        return Advice(Tier.ESCALATION_REQUEST, "LARGE_MODEL_NOT_INTERACTIVE", thin)
    return Advice(Tier.LARGE_MODEL_EXCLUSIVE, "LARGE_MODEL_MEASURED_SUFFICIENT", thin)
