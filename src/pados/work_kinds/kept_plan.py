# SPDX-License-Identifier: AGPL-3.0-only
"""A plan too long to be copied into its work request is kept once, with the goal, and named by digest.

The stored request then holds ``work = reference(...)`` instead of the text and the inputs of every step. The approval
names the request, the request names the digests, and the digests cover the whole content: whoever reads the plan
(``content``) gets exactly what was approved or a refusal. Requests that hold their own work are read as before.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from pados.execution.context import canonical_hash

SCHEMA = "pados.work-plan-ref.v1"
_DIGESTS = ("digest", "text_sha256", "work_sha256")


class KeptPlanChanged(ValueError):
    """The kept plan is missing or is not the one that was approved."""


def plan_digest(goal_hash: str, steps: Sequence[Mapping[str, Any]]) -> str:
    return canonical_hash({"goal": goal_hash, "steps": list(steps)})


def reference(*, goal_version_id: str, digest: str, steps: int, text: str, work: Mapping[str, Any]) -> dict[str, Any]:
    return {"schema": SCHEMA, "goal_version_id": goal_version_id, "step_count": steps, "digest": digest,
            "text_sha256": canonical_hash(text), "work_sha256": canonical_hash(dict(work))}


def reference_in(body: str) -> dict[str, Any] | None:
    """The reference a stored request body holds, or None when the body carries its own work."""
    try:
        work = json.loads(body)["work"]
    except (ValueError, KeyError, TypeError):
        return None
    return dict(work) if isinstance(work, dict) and work.get("schema") == SCHEMA else None


def content(found: Mapping[str, Any], graph: Mapping[str, Any] | None, *, goal_hash: str) -> dict[str, Any]:
    """The kept text and work of the plan ``found`` names, after every digest was checked again."""
    kept = graph or {}
    text, work, steps = kept.get("text"), kept.get("work"), kept.get("steps")
    if not isinstance(text, str) or not isinstance(work, dict) or not isinstance(steps, list):
        raise KeptPlanChanged("PLAN_CONTENT_CHANGED")
    now = reference(goal_version_id=str(found["goal_version_id"]), digest=plan_digest(goal_hash, steps),
                    steps=len(steps), text=text, work=work)
    if any(now[key] != found.get(key) for key in (*_DIGESTS, "step_count")):
        raise KeptPlanChanged("PLAN_CONTENT_CHANGED")
    return {"text": text, "work": work}
