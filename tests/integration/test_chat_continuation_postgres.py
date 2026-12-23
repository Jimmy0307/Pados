# SPDX-License-Identifier: AGPL-3.0-only
"""Going on in a new conversation over the real routes and PostgreSQL (see ``test_chat_postgres`` for the setting)."""
from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from pados.chat import store
from tests.integration.test_chat_postgres import World, world
from tests.runtime_plane.fake_runtime import FakeRuntime
from tests.runtime_plane.plane_support import plan_for

__all__ = ["world"]


def go_on(world: World, conversation: str, *, model: bool = True, **change: Any) -> Any:
    plan = world.planner.plans[0]
    chosen = {"provider_id": plan.provider.provider_id, "model_ref": plan.model_ref} if model else None
    return world.client.post(f"/control/chat/conversations/{conversation}/continue",
                             json={"idempotency_key": str(uuid4()), "title": "Pump, continued", "model": chosen, **change})


def shown(world: World, conversation: str) -> dict[str, Any]:
    found = world.client.get(f"/control/chat/conversations/{conversation}")
    assert found.status_code == 200, found.text
    return dict(found.json())


def use(world: World, conversation: str, words: str, method: str = "MODEL") -> Any:
    return world.client.post(f"/control/chat/conversations/{conversation}/summary", json={"text": words, "method": method})


def started(world: World, response: Any) -> tuple[str, list[dict[str, Any]]]:
    assert response.status_code == 200, response.text
    made = str(response.json()["conversation"]["id"])
    return made, shown(world, made)["messages"]


def answered(world: World, question: str = "Which pump leaks?") -> str:
    conversation = world.open()
    world.finished(world.ask(conversation, question))
    return conversation


def test_a_model_drafts_the_summary_and_a_person_uses_an_edited_one(world: World) -> None:
    with FakeRuntime(pieces=("Pump seven ", "leaks.")) as runtime:
        world.offer(plan_for(runtime))
        first = answered(world)
        before = shown(world, first)
        made, (carrier, draft) = started(world, go_on(world, first))
        drafted = world.until(draft["id"], "COMPLETE")
        assert "Which pump leaks?" in runtime.requests[-1]["body"]["messages"][-1]["content"]
        assert carrier["context"]["status"] == "DRAFT" and carrier["label"] == "UNVERIFIED_MODEL_OUTPUT"
        refused = world.ask(made, "And now?")
        assert refused.status_code == 409 and refused.json()["detail"] == "CHAT_SUMMARY_NOT_USED"

        kept = use(world, made, drafted["content"] + " Order a seal.").json()["messages"][0]
        assert (kept["context"]["status"], kept["context"]["edited"], kept["context"]["method"]) == ("USED", True, "MODEL")
        assert kept["label"] == "UNVERIFIED_MODEL_OUTPUT" and kept["context"]["model"] == "tiny:1b"
        world.finished(world.ask(made, "And now?"))
        messages = runtime.requests[-1]["body"]["messages"]
        assert "<summary>\nPump seven leaks. Order a seal.\n</summary>" in messages[-1]["content"]
        assert [item["role"] for item in messages] == ["system", "user"]  # the draft itself is not sent as an answer
        assert shown(world, first) == before  # the first conversation is not changed
        assert [item["questions"] for item in world.service.conversations(world.project_id) if item["id"] == made] == [1]
        with world.session() as session:
            purposes = session.execute(text("SELECT purpose FROM model_usage WHERE project_id = CAST(:p AS uuid) "
                                            "ORDER BY recorded_at"), {"p": world.project_id}).scalars().all()
        assert purposes == ["CHAT", "CHAT_SUMMARY", "CHAT"]


def test_a_used_summary_cannot_be_replaced_and_the_same_text_changes_nothing(world: World) -> None:
    with FakeRuntime() as runtime:
        world.offer(plan_for(runtime))
        made, _ = started(world, go_on(world, answered(world), model=False))
        assert use(world, made, "  ").status_code == 422
        assert use(world, made, "Pump.", "LAST_TURNS").status_code == use(world, made, "Pump.", "LAST_TURNS").status_code == 200
        assert use(world, made, "Other.").json()["detail"] == "CHAT_SUMMARY_ALREADY_USED"
        assert use(world, world.open(), "Pump.").json()["detail"] == "CHAT_SUMMARY_NOT_FOUND"


def test_when_the_model_fails_the_last_turns_are_ready(world: World) -> None:
    with FakeRuntime() as runtime:
        world.offer(plan_for(runtime))
        first = answered(world)
        runtime.status = 500
        made, (carrier, draft) = started(world, go_on(world, first))
        world.until(draft["id"], "FAILED")
        assert "Which pump leaks?" in carrier["context"]["fallback"] and "Hello world" in carrier["context"]["fallback"]
        runtime.status = 200
        again = world.client.post(f"/control/chat/messages/{draft['id']}/retry", json={"idempotency_key": "again-key-1"})
        assert world.finished(again)["content"] == "Hello world"
        kept = use(world, made, carrier["context"]["fallback"]).json()["messages"][0]["context"]
        assert (kept["method"], kept["edited"], kept["model"]) == ("LAST_TURNS", False, None)


def test_the_same_key_starts_one_conversation_and_a_full_one_can_go_on(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeRuntime() as runtime:
        world.offer(plan_for(runtime))
        first = answered(world)
        with monkeypatch.context() as patch:
            patch.setattr(store, "MAX_MESSAGES", 3)
            assert shown(world, first)["full"] is True
        one, _ = started(world, go_on(world, first, idempotency_key="same-key-1"))
        two, _ = started(world, go_on(world, first, idempotency_key="same-key-1"))
        assert one == two and shown(world, first)["full"] is False


def test_an_empty_conversation_and_a_gateway_model_are_refused(world: World) -> None:
    with FakeRuntime() as runtime:
        world.offer(plan_for(runtime))
        assert go_on(world, world.open()).json()["detail"] == "CHAT_NOTHING_TO_CONTINUE"
        first = answered(world)
        world.offer(replace(world.planner.plans[0], bound=None))
        assert go_on(world, first).json()["detail"] == "CHAT_SUMMARY_NEEDS_LOCAL_MODEL"
        assert len(runtime.requests) == 1


def test_a_summary_of_something_now_restricted_is_not_sent(world: World) -> None:
    with FakeRuntime() as runtime:
        world.offer(plan_for(runtime))
        made, _ = started(world, go_on(world, answered(world), model=False))
        use(world, made, "A secret pump.", "LAST_TURNS")
        with world.session() as session:
            session.execute(text("UPDATE chat_messages SET context = jsonb_set(context, '{classification}', '\"RESTRICTED\"') "
                                 "WHERE conversation_id = CAST(:c AS uuid)"), {"c": made})
        found = world.finished(world.ask(made, "And now?"))
        assert "secret pump" not in str(runtime.requests[-1]["body"]) and found["context"]["summary_included"] is False
        assert "HISTORY_NOT_PERMITTED" in [item["reason"] for item in found["context"]["omitted"]]
