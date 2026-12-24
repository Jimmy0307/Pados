# SPDX-License-Identifier: AGPL-3.0-only
"""The words of a goal plan: the complete text a person reads, the request that stands for it, and the approval summary.

A plan whose text or inputs do not fit into a work request is kept with the goal; the request names it by the goal
version and by digests (``pados.work_kinds.kept_plan``). Nothing is shortened without saying so.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pados.control.work_request_capture import MAX_CAPTURED_INTENT_CHARS
from pados.work_kinds import kept_plan
from pados.work_management import launch
from pados.work_management.common import GoalLineage

WORK_MAX_CHARS = 40_000  # of the inputs, inside a stored request body of 65,536 characters
SUMMARY_STEPS_MAX = 3500


@dataclass(frozen=True)
class Asked:
    """What goes into the work request, and the complete text for the plan record."""

    title: str
    body: str
    work: dict[str, Any] | None
    text: str
    kept: dict[str, Any] | None  # the work of all steps, when the request only names it


def title(goal: GoalLineage) -> str:
    return str(goal.current["objective"])[:120]


def full_text(goal: GoalLineage, steps: Sequence[Mapping[str, Any]]) -> str:
    current = goal.current
    lines = [str(current["objective"]), *(f"- {item}" for item in current["success_criteria"])]
    for step in steps:
        lines.append(f"{step['sequence']}. {step['title']}")
        # Indented, so that no line of a description can look like another numbered step.
        lines.extend(f"    {line}" for line in str(step["description"]).splitlines() if line.strip())
        lines.extend(f"  - {one}" for one in step["acceptance_criteria"])
        lines.extend(f"  = {one}" for one in launch.input_lines(step))
    return "\n".join(lines)


def asked(goal: GoalLineage, steps: Sequence[Mapping[str, Any]], digest: str) -> Asked:
    head, text, work = title(goal), full_text(goal, steps), launch.frozen_work(steps)
    small = work is None or len(json.dumps(work, ensure_ascii=False)) <= WORK_MAX_CHARS
    if small and len(head) + 2 + len(text) <= MAX_CAPTURED_INTENT_CHARS:
        return Asked(head, text, work, text, None)
    kept = launch.frozen_work(steps, own_text=True) or {}
    version = str(goal.current["id"])
    body = (f"{goal.current['objective']}\nThe complete plan has {len(steps)} steps and is kept with the goal "
            f"(goal version {version}, plan sha256 {digest}).")
    return Asked(head, body, kept_plan.reference(goal_version_id=version, digest=digest, steps=len(steps), text=text,
                                                 work=kept), text, kept)


def summary(goal: GoalLineage, steps: Sequence[Mapping[str, Any]], digest: str) -> str:
    lines = [f"{step['sequence']}. [{step['work_kind']}] {step['title']}" for step in steps]
    listed: list[str] = []
    for line in lines:
        if sum(len(one) + 1 for one in listed) + len(line) > SUMMARY_STEPS_MAX:
            listed.append(f"... and {len(lines) - len(listed)} more steps; read the complete plan on the goal page or under Decisions")
            break
        listed.append(line)
    shown = "\n".join(listed)
    return (f"{title(goal)}\n{shown}\nEvery step only reads; a failed step runs at most once more.\n"
            f"plan sha256 {digest}")
