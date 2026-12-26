# SPDX-License-Identifier: AGPL-3.0-only
"""When a cloud offer is made, and what happens when a person approves one (see ``pados.chat.escalation``)."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import SQLAlchemyError

from pados.chat import continuation, store
from pados.chat.escalation import (
    FAILURES_NEEDED,
    LEAVES_AT_MOST,
    NO_LOCAL_MODEL,
    NO_LOCAL_SIGHT,
    NOT_GOOD_ENOUGH,
    REPEATED_FAILURE,
    WINDOW_TOO_SMALL,
    Approval,
    content_digest,
    failed_locally,
    may_leave,
    offer_view,
)
from pados.chat.pictures import Attached, ids_of
from pados.chat.prompt import Prompt, QuestionTooLong
from pados.control.product_errors import require_uuid
from pados.enterprise.classification import DataClassification
from pados.providers.execution_binding import ExecutionBindingRefused
from pados.providers.setup import SetupError
from pados.runtime_plane.plan import CallPlan
from pados.runtime_plane.spending import SpendingRefused
from pados.runtime_plane.spending_guard import ApprovedCost, record_audit
from pados.runtime_plane.suggestion import KINDS, tier_advice

if TYPE_CHECKING:
    from pados.chat.service import ChatService

Build = Callable[[CallPlan], Prompt]


def _cut(prompt: Prompt) -> bool:
    """Whether a document that the person chose did not fit."""
    return prompt.context["mode"] == "SELECTED" and any(item["reason"] == "OVER_BUDGET" for item in prompt.context["omitted"])


@dataclass(frozen=True)
class Reading:
    """The offers of this moment and what each would send."""

    view: dict[str, Any]
    question: str
    question_id: str | None
    request: dict[str, Any]
    digests: Mapping[str, str] = field(default_factory=dict)  # by offer id, of the text it would send


@dataclass(frozen=True)
class _Plans:
    local: list[CallPlan]
    gateways: list[CallPlan]
    refused: list[dict[str, str]]  # why each other local model can not be used
    blind_local: bool = False  # a local model may answer here, but can not take the pictures
    blind_gateway: bool = False


class CloudOffers:
    def __init__(self, service: ChatService) -> None:
        self.service = service

    def _plans(self, project_id: str, level: DataClassification, pictures: tuple[Attached, ...]) -> _Plans:
        local: list[CallPlan] = []
        gateways: list[CallPlan] = []
        refused: list[dict[str, str]] = []
        blind = {True: False, False: False}  # by "is a gateway"
        for candidate in self.service.planner.candidates():
            try:
                plan = self.service.planner.plan(candidate, project_id=project_id, classification=level)
            except ExecutionBindingRefused as exc:
                if candidate.provider.kind != "enterprise_gateway":
                    refused.append({"model": candidate.model, "code": exc.refusal.code})
                continue
            code = self.service.vision.of_plan(plan).refusal if pictures else None
            if code is not None:
                blind[plan.bound is None] = True
                refused += [{"model": plan.model, "code": code}] if plan.bound is not None else []
                continue
            (gateways if plan.bound is None else local).append(plan)
        return _Plans(local, gateways, refused, blind[False], blind[True])

    @staticmethod
    def _reasons(plans: _Plans, build: Build, failures: int, task: str | None) -> tuple[str, ...]:
        local = plans.local
        found = [] if local else [NO_LOCAL_SIGHT if plans.blind_local else NO_LOCAL_MODEL]
        if local:
            whole = False
            for plan in local:
                try:
                    whole = whole or not _cut(build(plan))
                except QuestionTooLong:
                    continue
            if not whole:
                found.append(WINDOW_TOO_SMALL)
        if failures >= FAILURES_NEEDED:
            found.append(REPEATED_FAILURE)
        if task is not None and tier_advice(KINDS[task], interactive=True).reason == "NO_LOCAL_MODEL_MEASURED_SUFFICIENT":
            found.append(NOT_GOOD_ENOUGH)
        return tuple(found)

    def _context(self, conversation_id: str, question: str, message_id: str | None) -> tuple[
            dict[str, Any], DataClassification, list[dict[str, Any]], str, str | None, dict[str, Any]]:
        """The conversation, the project's level, the messages, the question with its id when it was asked before, and
        the document settings it was asked with."""
        with self.service.sessions() as session:
            found = self.service.conversation(session, conversation_id)
            level = self.service.level(session, found["project_id"])
            messages = store.messages(session, found["id"])
        if continuation.is_draft(continuation.carrier_of(messages)):
            self.service.refuse("CHAT_SUMMARY_NOT_USED", 409)
        if message_id is None:
            self.service.check_question(question)
            return found, level, messages, question, None, {}
        wanted = require_uuid(message_id)
        answer = next((item for item in messages if item["id"] == wanted and item["role"] == "assistant"), None)
        asked = next((item for item in messages if answer and item["id"] == answer["reply_to"]), None)
        if asked is None or continuation.kind_of(asked):  # drafting a summary stays on this computer
            self.service.refuse("MESSAGE_NOT_FOUND", 404)
        with self.service.sessions() as session:
            first = (store.message(session, wanted) or {}).get("request") or {}
        kept = {"mode": first.get("mode"), "documents": first.get("documents"),
                "knowledge_documents": first.get("knowledge_documents"), "pictures": ids_of(asked)}
        return found, level, messages, asked["content"], asked["id"], kept

    def _read(self, conversation_id: str, request: dict[str, Any]) -> Reading:
        found, level, messages, question, question_id, kept = self._context(
            conversation_id, request.get("question") or "", request.get("message_id"))
        request = {**request, **kept}
        view: dict[str, Any] = {"offers": [], "reasons": [], "refusal": None, "local": [], "classification": level.value,
                                "highest_that_may_leave": LEAVES_AT_MOST.value}
        if not may_leave(level):  # before anything about a gateway is looked at
            return Reading({**view, "refusal": "CLASSIFICATION_STAYS_LOCAL"}, question, question_id, request)
        pictures = self.service.pictures.load(found["id"], request.get("pictures") or ())
        plans = self._plans(found["project_id"], level, pictures)
        build = self.service.builder(found["project_id"], messages, question_id, question, request, pictures)
        reasons = self._reasons(plans, build, failed_locally(messages, question_id), request.get("task"))
        view = {**view, "reasons": list(reasons), "local": plans.refused}
        if not reasons:
            return Reading({**view, "refusal": "LOCAL_MODEL_CAN_ANSWER"}, question, question_id, request)
        digests: dict[str, str] = {}
        offers = []
        for plan in plans.gateways:
            try:
                prompt = build(plan)
            except QuestionTooLong:
                continue
            offer = offer_view(plan, prompt, reasons, self.service.spending)
            digests[offer["offer_id"]] = content_digest(prompt)
            offers.append(offer)
        refusal = None if offers else "NO_CLOUD_MODEL_FITS" if plans.gateways else \
            "NO_CLOUD_MODEL_KNOWN_TO_SEE" if plans.blind_gateway else "NO_AUTHORIZED_CLOUD_MODEL"
        return Reading({**view, "offers": offers, "refusal": refusal}, question, question_id, request, digests)

    def _checked(self, conversation_id: str, request: dict[str, Any]) -> Reading:
        try:
            return self._read(conversation_id, request)
        except ExecutionBindingRefused as exc:
            self.service.refuse(exc.refusal.code, 503)
        except SetupError as exc:
            self.service.refuse(exc.code, exc.status)
        except SpendingRefused as exc:
            self.service.refuse(exc.code, 503)

    def offer(self, conversation_id: str, request: dict[str, Any]) -> dict[str, Any]:
        """What could be offered now. Sends nothing and stores nothing."""
        return self._checked(conversation_id, request).view

    def approve(self, conversation_id: str, *, offer_id: str, client_key: str, request: dict[str, Any]) -> dict[str, Any]:
        """Send this one question as offered. The offer is made again first: what changed since needs a new look."""
        if (known := self.service.answered(conversation_id, client_key)) is not None:
            return known
        found = self._checked(conversation_id, request)
        offer = next((item for item in found.view["offers"] if item["offer_id"] == offer_id), None)
        if offer is None:
            self.service.refuse("CLOUD_OFFER_CHANGED", 409)
        if offer["cost"]["refusal"] is not None:
            self.service.refuse(offer["cost"]["refusal"], 409)
        self._audit(conversation_id, offer, found.view, found.digests[offer_id])
        chosen = {"provider_id": offer["provider_id"], "model_ref": offer["model_ref"], "mode": found.request.get("mode") or "OFF",
                  "documents": list(found.request.get("documents") or ()),
                  "knowledge_documents": list(found.request.get("knowledge_documents") or ()), "fallback": False}
        most = offer["cost"]["most"]
        agreed = ApprovedCost(None if most is None else Decimal(most), offer["cost"]["currency"])
        return self.service.start_approved(conversation_id, client_key=client_key, request=chosen, question=found.question,
                                           question_id=found.question_id, pictures=found.request.get("pictures") or (),
                                           approval=Approval(offer_id, tuple(found.view["reasons"]), found.digests[offer_id], agreed))

    def _audit(self, conversation_id: str, offer: dict[str, Any], view: dict[str, Any], digest: str) -> None:
        """Written before anything leaves; without the record nothing does. It holds no text of the question."""
        after = {"conversation_id": conversation_id, "offer_id": offer["offer_id"], "provider_id": offer["provider_id"],
                 "model_ref": offer["model_ref"], "destination": offer["destination"], "reasons": view["reasons"],
                 "classification": view["classification"], "content_sha256": digest,
                 "estimated_tokens": offer["leaves"]["estimated_tokens"], "documents": len(offer["leaves"]["documents"]),
                 "pictures": len(offer["leaves"]["pictures"]),
                 "most_cost": offer["cost"]["most"], "currency": offer["cost"]["currency"]}
        try:
            with self.service.sessions() as session:
                record_audit(session, entity="chat_cloud_escalation", name=offer["offer_id"], event="CLOUD_ESCALATION_APPROVED",
                             actor="control-center", after=after)
        except SQLAlchemyError:
            self.service.refuse("AUDIT_NOT_WRITTEN", 503)
