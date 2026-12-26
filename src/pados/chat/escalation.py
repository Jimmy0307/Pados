# SPDX-License-Identifier: AGPL-3.0-only
"""An offer to send ONE question to a cloud model when no model on this computer can answer it. Never automatic.

The offer says why, who would get what, what it can cost and what the limit is. A person approves exactly that offer;
the approval names a digest of the text, so anything that changed in between needs a new offer. Data above INTERNAL
gets no offer at all. The model behind the offer must have been authorized for the project at the terminal before:
an approval here opens no new way out, it only uses one that a person opened.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pados.chat.prompt import Prompt
from pados.enterprise.classification import DataClassification
from pados.providers.execution_binding import record_endpoint
from pados.runtime_plane.plan import CallPlan
from pados.runtime_plane.spending_guard import ApprovedCost, SpendingGuard

NO_LOCAL_MODEL = "NO_LOCAL_MODEL"
NO_LOCAL_SIGHT = "NO_LOCAL_MODEL_SEES_PICTURES"
WINDOW_TOO_SMALL = "LOCAL_WINDOW_TOO_SMALL"
REPEATED_FAILURE = "LOCAL_ANSWERS_FAILED"
NOT_GOOD_ENOUGH = "LOCAL_MODELS_MEASURED_NOT_GOOD_ENOUGH"
FAILURES_NEEDED = 2
LEAVES_AT_MOST = DataClassification.INTERNAL
ESTIMATED_ANSWER_TOKENS_NOTE = "MOST_ASSUMES_THE_LONGEST_ANSWER"


@dataclass(frozen=True)
class Approval:
    """What a person agreed to: this text, to this model, for these reasons."""

    offer_id: str
    reasons: tuple[str, ...]
    content: str  # digest of the text that was shown to leave
    cost: ApprovedCost  # the most it was said to cost

    def view(self) -> dict[str, Any]:
        return {"offer_id": self.offer_id, "reasons": list(self.reasons)}


def may_leave(level: DataClassification) -> bool:
    return LEAVES_AT_MOST.permits(level)


def content_digest(prompt: Prompt) -> str:
    """Everything that would leave: the text, and each picture by its digest."""
    sent: Any = prompt.messages if not prompt.pictures else {
        "messages": prompt.messages, "pictures": [item.sha256 for item in prompt.pictures]}
    return hashlib.sha256(json.dumps(sent, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def offer_id(plan: CallPlan, prompt: Prompt, reasons: tuple[str, ...], cost: Mapping[str, Any]) -> str:
    """Bound to the contract (inside the reference), the text, the reasons and the price that was shown."""
    shown = {"model_ref": plan.model_ref, "content": content_digest(prompt), "reasons": sorted(reasons),
             "level": plan.classification.value, "most": cost["most"], "currency": cost["currency"]}
    return hashlib.sha256(json.dumps(shown, sort_keys=True).encode("utf-8")).hexdigest()


def failed_locally(messages: list[dict[str, Any]], question_id: str | None) -> int:
    """How often a model on this computer already failed at this question. A stop by the person is no failure."""
    return 0 if question_id is None else sum(
        item["role"] == "assistant" and item["reply_to"] == question_id and item["state"] in {"FAILED", "TRUNCATED"}
        and bool((item["model"] or {}).get("measured")) for item in messages)


def offer_view(plan: CallPlan, prompt: Prompt, reasons: tuple[str, ...], spending: SpendingGuard) -> dict[str, Any]:
    assert plan.gateway is not None
    context = prompt.context
    cost = spending.outlook(plan.provider.provider_id, plan.model, prompt.messages, prompt.estimated_tokens,
                            plan.max_output_tokens, prompt.pictures)
    return {
        "offer_id": offer_id(plan, prompt, reasons, cost), "provider_id": plan.provider.provider_id,
        "provider_name": plan.provider.display_name or plan.provider.provider_id, "model": plan.model,
        "model_ref": plan.model_ref, "destination": record_endpoint(plan.gateway.contract.base_url),
        "leaves": {"earlier_turns": context["history_turns"], "summary": bool(context.get("summary_included")),
                   "estimated_tokens": prompt.estimated_tokens,
                   "documents": sorted({str(item["document"]) for item in context["sources"]}),
                   "pictures": [{key: item[key] for key in ("id", "name", "width", "height", "made_by")}
                                for item in context.get("pictures") or ()],
                   "left_out": len(context["omitted"]) + context["history_dropped"]},
        "classification": {"project": plan.classification.value, "highest_that_may_leave": LEAVES_AT_MOST.value,
                           "permitted": may_leave(plan.classification)},
        "cost": cost, "note": ESTIMATED_ANSWER_TOKENS_NOTE}
