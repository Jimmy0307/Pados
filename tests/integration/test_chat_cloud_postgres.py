# SPDX-License-Identifier: AGPL-3.0-only
"""The cloud offer, its approval and the spending limit over the real routes, PostgreSQL and the gateway simulator."""
from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from pados.compute_node.gateway import GatewayBackend
from pados.compute_node.gateway_contract import parse_gateway_contract
from pados.enterprise.classification import DataClassification
from pados.providers.execution_binding import refuse
from pados.providers.setup import parse_settings
from pados.runtime_plane import usage
from pados.runtime_plane.plan import CallPlan, Candidate, gateway_model_ref
from pados.runtime_plane.spending import Limit
from tests.compute_node.gateway_support import KEY_ENV, running_sim, sim_contract, sim_control, sim_key, sim_stats
from tests.integration.test_chat_continuation_postgres import answered, go_on, started, use
from tests.integration.test_chat_postgres import Planner, World, _forget_origins, world
from tests.runtime_plane.fake_runtime import FakeRuntime
from tests.runtime_plane.plane_support import plan_for

__all__ = ["world"]
PUBLIC = DataClassification.PUBLIC


class Offering(Planner):
    def candidates(self) -> list[Candidate]:
        return [Candidate(plan.provider, plan.model, plan.model_ref) for plan in self.plans]


class Cloud:
    def __init__(self, world: World, port: int, folder: Path) -> None:
        self.world, self.port = world, port
        world.planner = Offering(world.project_id, [])
        world.service = world.make()
        self.name = f"gw-{uuid4().hex[:8]}"
        contract = parse_gateway_contract({**sim_contract(f"http://127.0.0.1:{port}"), "provider_id": self.name})
        provider = parse_settings({"provider_id": self.name, "kind": "enterprise_gateway", "enabled": True,
                                   "contract_path": str(folder / "gateway.json"), "project_ids": ["*"],
                                   "max_classification": "INTERNAL", "limits": {"max_concurrent_calls": 4}})
        self.plan = CallPlan(provider, "sim-small", gateway_model_ref(self.name, "sim-small", contract), 4096, 64,
                             DataClassification.INTERNAL, gateway=GatewayBackend(self.name, contract=contract))

    def level(self, value: str) -> None:
        with self.world.session() as session:
            session.execute(text("UPDATE projects SET classification = :l WHERE id = CAST(:id AS uuid)"),
                            {"l": value, "id": self.world.project_id})

    def price(self, per_million: str) -> None:
        with self.world.session() as session:
            usage.set_price(session, provider_id=self.name, model_name="sim-small", currency="USD",
                            input_per_million=Decimal(per_million), output_per_million=Decimal(per_million))

    def limit(self, amount: str, currency: str = "USD") -> None:
        self.world.service.spending.set_limit(self.name, Limit(currency, Decimal(amount)), actor="test")

    def calls(self) -> int:
        return int(sim_stats(self.port)["generate_requests"])

    def look(self, conversation: str, question: str = "Why does the pump fail?", **body: Any) -> dict[str, Any]:
        response = self.world.client.post(f"/control/chat/conversations/{conversation}/cloud-offer",
                                          json={"question": question, **body})
        assert response.status_code == 200, response.text
        return dict(response.json())

    def approve(self, conversation: str, offer_id: str, question: str = "Why does the pump fail?", **body: Any) -> Any:
        return self.world.client.post(f"/control/chat/conversations/{conversation}/cloud-approval", json={
            "question": question, "offer_id": offer_id, "idempotency_key": str(uuid4()), **body})

    def audit(self, event: str) -> list[dict[str, Any]]:
        with self.world.session() as session:
            return [dict(row) for row in session.execute(text(
                "SELECT after_state FROM audit_events WHERE event_type = :e AND after_state ->> 'provider_id' = :p "
                "ORDER BY created_at"), {"e": event, "p": self.name}).scalars()]


@pytest.fixture
def cloud(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Cloud]:
    key = sim_key()
    monkeypatch.setenv(KEY_ENV, key)
    with running_sim(key) as port:
        yield Cloud(world, port, tmp_path)


def test_without_a_local_model_one_approval_sends_one_question(world: World, cloud: Cloud) -> None:
    world.offer(cloud.plan)
    conversation = world.open()
    view = cloud.look(conversation)
    (offer,) = view["offers"]
    assert view["reasons"] == ["NO_LOCAL_MODEL"] and offer["provider_id"] == cloud.name
    assert offer["destination"].startswith("http://127.0.0.1") and offer["classification"]["permitted"] is True
    assert (offer["cost"]["basis"], offer["cost"]["most"]) == ("UNKNOWN", None)  # no price was entered, none is invented
    assert cloud.calls() == 0 and cloud.audit("CLOUD_ESCALATION_APPROVED") == []
    answered = world.finished(cloud.approve(conversation, offer["offer_id"]))
    assert answered["model"]["escalation"] == {"offer_id": offer["offer_id"], "reasons": ["NO_LOCAL_MODEL"]}
    (record,) = cloud.audit("CLOUD_ESCALATION_APPROVED")
    assert record["classification"] == "INTERNAL" and record["reasons"] == ["NO_LOCAL_MODEL"]
    assert "pump" not in json.dumps(record) and cloud.calls() == 1
    again = world.client.post(f"/control/chat/messages/{answered['id']}/retry", json={"idempotency_key": "again-again"})
    assert again.status_code == 409 and again.json()["detail"] == "CLOUD_APPROVAL_NEEDED" and cloud.calls() == 1


def test_a_carried_summary_is_shown_in_the_offer_and_is_what_leaves(world: World, cloud: Cloud,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeRuntime() as runtime:
        world.offer(plan_for(runtime))
        made, _ = started(world, go_on(world, answered(world), model=False))
    world.offer(cloud.plan)
    draft = world.client.post(f"/control/chat/conversations/{made}/cloud-offer", json={"question": "And now?"})
    assert draft.status_code == 409 and draft.json()["detail"] == "CHAT_SUMMARY_NOT_USED"
    assert use(world, made, "Pump seven leaks.", "LAST_TURNS").status_code == 200
    (offer,) = cloud.look(made, "And now?")["offers"]
    assert offer["leaves"]["summary"] is True
    (plain,) = cloud.look(world.open(), "And now?")["offers"]
    assert plain["leaves"]["summary"] is False and plain["offer_id"] != offer["offer_id"]
    sent: list[str] = []
    real = GatewayBackend.run

    def listen(self: GatewayBackend, capability: Any, model: str, request: Any, **rest: Any) -> Any:
        sent.append(json.dumps(request))
        return real(self, capability, model, request, **rest)

    monkeypatch.setattr(GatewayBackend, "run", listen)
    world.finished(cloud.approve(made, offer["offer_id"], "And now?"))
    assert len(sent) == 1 and "Pump seven leaks." in sent[0]


def test_a_changed_question_level_or_model_needs_a_new_offer(world: World, cloud: Cloud) -> None:
    world.offer(cloud.plan)
    conversation = world.open()
    offer_id = cloud.look(conversation)["offers"][0]["offer_id"]
    changed = cloud.approve(conversation, offer_id, question="Something else")
    assert changed.status_code == 409 and changed.json()["detail"] == "CLOUD_OFFER_CHANGED"
    world.offer(replace(cloud.plan, model_ref=cloud.plan.model_ref + "0"))
    assert cloud.approve(conversation, offer_id).json()["detail"] == "CLOUD_OFFER_CHANGED"
    world.offer(cloud.plan)
    cloud.level("confidential")
    assert cloud.approve(conversation, offer_id).json()["detail"] == "CLOUD_OFFER_CHANGED"
    assert cloud.calls() == 0 and cloud.audit("CLOUD_ESCALATION_APPROVED") == []


@pytest.mark.parametrize("level", ["confidential", "restricted"])
def test_classified_data_never_gets_an_offer(world: World, cloud: Cloud, level: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Offering, "plan", lambda *_, **__: cloud.plan)  # even with a planner that would allow it
    world.offer(cloud.plan)
    conversation = world.open()
    cloud.level(level)
    view = cloud.look(conversation)
    assert (view["offers"], view["refusal"]) == ([], "CLASSIFICATION_STAYS_LOCAL") and cloud.calls() == 0


def test_no_offer_while_a_local_model_can_answer(world: World, cloud: Cloud) -> None:
    with FakeRuntime() as runtime:
        world.offer(plan_for(runtime), cloud.plan)
        view = cloud.look(world.open())
    assert (view["offers"], view["refusal"]) == ([], "LOCAL_MODEL_CAN_ANSWER")


def test_a_small_window_or_two_failures_make_an_offer(world: World, cloud: Cloud) -> None:
    with FakeRuntime(status=500) as runtime:
        world.offer(plan_for(runtime, window=1200, output=768), cloud.plan)
        conversation = world.open()
        assert cloud.look(conversation, "word " * 600)["reasons"] == ["LOCAL_WINDOW_TOO_SMALL"]
        first = world.finished(world.ask(conversation, "Why?"), "FAILED")
        assert cloud.look(conversation, "", message_id=first["id"])["refusal"] == "LOCAL_MODEL_CAN_ANSWER"
        second = world.finished(world.client.post(f"/control/chat/messages/{first['id']}/retry",
                                                  json={"idempotency_key": "second-try"}), "FAILED")
        view = cloud.look(conversation, "", message_id=second["id"])
        assert view["reasons"] == ["LOCAL_ANSWERS_FAILED"] and cloud.calls() == 0
        sent = cloud.approve(conversation, view["offers"][0]["offer_id"], "", message_id=second["id"])
        assert world.finished(sent)["reply_to"] == first["reply_to"] and cloud.calls() == 1


def test_an_offer_for_a_failed_answer_shows_the_documents_it_was_asked_with(world: World, cloud: Cloud) -> None:
    (world.folder / "notes.md").write_text("The pump failed on Monday.", encoding="utf-8")
    world.offer(cloud.plan)
    conversation = world.open()
    asked = world.finished(world.ask(conversation, mode="SELECTED", documents=["notes.md"]))
    view = cloud.look(conversation, "", message_id=asked["id"])  # the page does not know the documents any more
    assert view["offers"][0]["leaves"]["documents"] == ["notes.md"]


def test_a_failed_audit_record_stops_the_call(world: World, cloud: Cloud, monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy.exc import OperationalError

    from pados.chat import cloud_offers

    def broken(*_: Any, **__: Any) -> None:
        raise OperationalError("x", {}, Exception("down"))

    world.offer(cloud.plan)
    conversation = world.open()
    offer_id = cloud.look(conversation)["offers"][0]["offer_id"]
    monkeypatch.setattr(cloud_offers, "record_audit", broken)
    assert cloud.approve(conversation, offer_id).json()["detail"] == "AUDIT_NOT_WRITTEN" and cloud.calls() == 0


def test_a_limit_without_a_price_or_above_the_rest_refuses_before_anything_leaves(world: World, cloud: Cloud) -> None:
    world.offer(cloud.plan)
    conversation = world.open()
    cloud.limit("5")
    failed = world.finished(world.ask(conversation), "FAILED")
    assert failed["error_code"] == "SPENDING_COST_UNKNOWN"
    view = cloud.look(conversation)
    assert view["offers"][0]["cost"]["refusal"] == "SPENDING_COST_UNKNOWN"
    assert cloud.approve(conversation, view["offers"][0]["offer_id"]).json()["detail"] == "SPENDING_COST_UNKNOWN"
    cloud.price("1000000")  # one unit a token
    assert world.finished(world.ask(conversation), "FAILED")["error_code"] == "SPENDING_LIMIT_REACHED"
    assert cloud.calls() == 0
    assert [row["code"] for row in cloud.audit("SPENDING_REFUSED")] == ["SPENDING_COST_UNKNOWN", "SPENDING_LIMIT_REACHED"]
    (limit,) = cloud.audit("SPENDING_LIMIT_SET")
    assert (limit["currency"], limit["amount"]) == ("USD", "5")


def test_the_measured_cost_replaces_the_hold(world: World, cloud: Cloud) -> None:
    world.offer(cloud.plan)
    cloud.price("10")
    cloud.limit("1")
    answered = world.finished(world.ask(world.open()))
    book = world.service.spending.ledger.read()
    used = book.used(cloud.name, world.service.spending.ledger.month(), "USD")
    assert book.holds == () and used == Decimal(str(answered["usage"]["cost"])) > 0


def test_calls_at_the_same_time_can_not_pass_the_limit_together(world: World, cloud: Cloud) -> None:
    world.offer(cloud.plan)
    cloud.price("1000000")
    probe = cloud.look(world.open())["offers"][0]["cost"]
    cloud.limit(str(Decimal(probe["most"]) + 1))  # room for exactly one at its maximum
    sim_control(cloud.port, "slow", delay=1.0)
    results: list[dict[str, Any]] = []

    def ask() -> None:
        results.append(world.finished(world.ask(world.open(), "Why does the pump fail?"), "COMPLETE", "FAILED"))

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for item in threads:
        item.start()
    for item in threads:
        item.join(30)
    refused = [item for item in results if item["error_code"] == "SPENDING_LIMIT_REACHED"]
    assert len(results) == 4 and len(refused) >= 1
    ledger = world.service.spending.ledger
    assert ledger.read().used(cloud.name, ledger.month(), "USD") <= Decimal(probe["most"]) + 1


def test_a_refusal_of_the_planner_is_shown_for_the_local_model(world: World, cloud: Cloud,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeRuntime() as runtime:
        local = plan_for(runtime)
    real = Offering.plan

    def plan(self: Offering, candidate: Candidate, **kwargs: Any) -> CallPlan:
        if candidate.model_ref == local.model_ref:
            raise refuse("MEASURED_INELIGIBLE")
        return real(self, candidate, **kwargs)

    monkeypatch.setattr(Offering, "plan", plan)
    world.offer(local, cloud.plan)
    view = cloud.look(world.open())
    assert view["local"] == [{"model": "tiny:1b", "code": "MEASURED_INELIGIBLE"}] and len(view["offers"]) == 1


# --- what may leave with the history --------------------------------------------------------------------------------
def _reasons(message: dict[str, Any]) -> list[str]:
    return [item["reason"] for item in message["context"]["omitted"]]


def test_a_conversation_without_recorded_origins_stays_on_this_computer(world: World, cloud: Cloud,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Rows from before the origins were stored: the first answer had no history and is known; the second one repeats
    something that nobody can name any more, so it and all that follows do not go to a cloud."""
    sent: list[str] = []
    real = GatewayBackend.run

    def listen(self: GatewayBackend, capability: Any, model: str, request: Any, **rest: Any) -> Any:
        sent.append(json.dumps(request))
        return real(self, capability, model, request, **rest)

    monkeypatch.setattr(GatewayBackend, "run", listen)
    with FakeRuntime(pieces=("first words",)) as runtime:
        local = plan_for(runtime)
        world.offer(local)
        conversation = world.open()
        world.finished(world.ask(conversation, "One?"))
        runtime.pieces = ("second words",)
        world.finished(world.ask(conversation, "Two?"))
        _forget_origins(world, conversation)
        runtime.pieces = ("third words",)
        kept = world.finished(world.ask(conversation, "Three?"))  # a model on this computer still gets all of it
        assert "second words" in json.dumps(runtime.requests[-1]["body"]) and _reasons(kept) == []
        assert kept["context"]["origins_known"] is False  # and passes the doubt on
    world.offer(cloud.plan)
    asked = world.finished(world.ask(conversation, "Four?"))
    assert "first words" in sent[0] and "second words" not in sent[0] and "third words" not in sent[0]
    assert {"document": "conversation (2)", "reason": "HISTORY_ORIGINS_UNKNOWN"} in asked["context"]["omitted"]
    assert asked["context"]["origins_known"] is True


def test_an_old_summary_goes_to_no_cloud_and_a_new_one_does(world: World, cloud: Cloud) -> None:
    with FakeRuntime() as runtime:
        world.offer(plan_for(runtime))
        made, _ = started(world, go_on(world, answered(world), model=False))
        assert use(world, made, "Pump seven leaks.", "LAST_TURNS").status_code == 200
    world.offer(cloud.plan)
    assert cloud.look(made, "And now?")["offers"][0]["leaves"]["summary"] is True
    _forget_origins(world, made)
    assert cloud.look(made, "And now?")["offers"][0]["leaves"]["summary"] is False
    assert _reasons(world.finished(world.ask(made, "And now?"))) == ["HISTORY_ORIGINS_UNKNOWN"]


# --- between the approval and the call ------------------------------------------------------------------------------
def test_a_price_that_rose_while_an_approved_question_waits_sends_nothing(world: World, cloud: Cloud) -> None:
    waiting, go, reserve = threading.Event(), threading.Event(), world.service.book.reserve

    @contextmanager
    def queued(*args: Any) -> Iterator[Any]:
        with reserve(*args) as place:
            waiting.set()
            go.wait(10)
            yield place

    world.service.book.reserve = queued  # type: ignore[method-assign, assignment]
    world.offer(cloud.plan)
    cloud.price("10")
    conversation = world.open()
    asked = cloud.approve(conversation, cloud.look(conversation)["offers"][0]["offer_id"])
    assert asked.status_code == 200 and waiting.wait(10)
    cloud.price("20")
    go.set()
    found = world.until(asked.json()["message"]["id"], "FAILED")
    assert found["error_code"] == "CLOUD_OFFER_CHANGED" and cloud.calls() == 0 and found["usage"] is None
    assert [row["code"] for row in cloud.audit("SPENDING_REFUSED")] == ["CLOUD_OFFER_CHANGED"]
