# SPDX-License-Identifier: AGPL-3.0-only
"""``/control/chat``: AI Chat for the Control Center, behind the single ``control_auth`` dependency.

SESSION SCOPES (``src/pados/identity/scopes.py``): a paired browser may read, open a conversation, ask, stop and ask
again. None of these can run a tool, change a project or approve anything, and the model must already be authorized for
the project by a person at the terminal. Approving a cloud offer sends one question to a model that was authorized the
same way, which a paired browser may also choose directly; the offer adds the reason, the cost and an audit record.
Deleting a conversation destroys a record and stays with the control token.

The stream is a view of a saved answer, not the answer itself. It can be opened late, twice or not at all.
"""
# No ``from __future__ import annotations``: FastAPI must see the route annotations built from the local
# ``control_auth`` dependency at definition time.
import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from pados.chat import store
from pados.chat.continuation import MAX_SUMMARY_CHARS
from pados.chat.picture_routes import register_picture_routes
from pados.chat.service import ChatRefused, ChatService
from pados.control.product_errors import ProductControlError
from pados.pictures.contract import MAX_PICTURES

LIVE_SECONDS, SAVED_SECONDS, BEAT_SECONDS = 0.08, 0.5, 10.0
MAX_STREAM_SECONDS = 60.0  # then the browser reconnects, which checks its session again


Task = Literal["QUESTION", "SUMMARY", "EXTRACTION", "REASONING", "CODE"]


class NewConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(max_length=40)
    title: str = Field(min_length=1, max_length=200, pattern=r"\S")


class ModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(max_length=40)
    model_ref: str = Field(max_length=300)
    mode: Literal["OFF", "SELECTED", "SEARCH"] = "OFF"
    documents: list[Annotated[str, Field(max_length=400)]] = Field(default_factory=list, max_length=20)
    knowledge_documents: list[UUID] = Field(default_factory=list, max_length=20)
    fallback: bool = False


class SummaryModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(max_length=40)
    model_ref: str = Field(max_length=300)


class Continue(BaseModel):
    """``model`` drafts the summary. Without it, the draft is a copy of the last questions and answers."""

    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=8, max_length=80)
    title: str = Field(min_length=1, max_length=200, pattern=r"\S")
    model: SummaryModel | None = None


class UseSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_SUMMARY_CHARS)
    method: Literal["MODEL", "LAST_TURNS"]


class Question(ModelRequest):
    """``pictures`` are ids of pictures attached to the conversation. They go to the model with this question only."""

    question: str = Field(min_length=1, max_length=32_000)
    pictures: list[UUID] = Field(default_factory=list, max_length=MAX_PICTURES)
    idempotency_key: str = Field(min_length=8, max_length=80)


class CloudQuestion(BaseModel):
    """A question that no local model could answer: a new one, or one asked before (``message_id`` of a failed answer)."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(default="", max_length=32_000)
    message_id: str | None = Field(default=None, max_length=40)
    mode: Literal["OFF", "SELECTED", "SEARCH"] = "OFF"
    documents: list[Annotated[str, Field(max_length=400)]] = Field(default_factory=list, max_length=20)
    knowledge_documents: list[UUID] = Field(default_factory=list, max_length=20)
    pictures: list[UUID] = Field(default_factory=list, max_length=MAX_PICTURES)  # of a new question; an old one has its own
    task: Task | None = None


class CloudApproval(CloudQuestion):
    offer_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=8, max_length=80)


class Retry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=8, max_length=80)
    model: ModelRequest | None = None


def _event(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


async def follow(service: ChatService, message_id: str, offset: int) -> AsyncIterator[str]:
    """Text from ``offset`` on, each state change, and at the end the whole saved message."""
    started = beat = time.monotonic()
    state = None
    while time.monotonic() - started < MAX_STREAM_SECONDS:
        live = service.live(message_id)
        if live is not None and live.state in store.ACTIVE:
            now, content, pause = live.state, live.text, LIVE_SECONDS
        else:
            saved = await run_in_threadpool(service.message, message_id)
            if saved["state"] not in store.ACTIVE:
                yield _event("done", {"message": saved})
                return
            now, content, pause = saved["state"], saved["content"], SAVED_SECONDS
        if now != state:
            state = now
            yield _event("state", {"state": now})
        if len(content) > offset:
            yield _event("text", {"offset": offset, "text": content[offset:], "next": len(content)})
            offset, beat = len(content), time.monotonic()
        elif time.monotonic() - beat > BEAT_SECONDS:
            beat = time.monotonic()
            yield ": waiting\n\n"
        await asyncio.sleep(pause)
    yield _event("reconnect", {"next": offset})


def _answer(handler: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return {"status": "ok", **handler()}
    except (ChatRefused, ProductControlError) as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


def _register_continuation(app: FastAPI, service: ChatService, *, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.post("/control/chat/conversations/{conversation_id}/continue")
    def chat_continue(conversation_id: str, payload: Continue, _: ControlAuth) -> object:
        request = payload.model.model_dump() if payload.model is not None else None
        return _answer(lambda: service.continue_in_new(conversation_id, client_key=payload.idempotency_key,
                                                       title=payload.title, request=request))

    @app.post("/control/chat/conversations/{conversation_id}/summary")
    def chat_use_summary(conversation_id: str, payload: UseSummary, _: ControlAuth) -> object:
        return _answer(lambda: service.use_summary(conversation_id, text=payload.text, method=payload.method))


def register_chat_routes(app: FastAPI, service: ChatService, *, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]
    run = _answer
    _register_continuation(app, service, control_auth=control_auth)
    register_picture_routes(app, service, control_auth=control_auth, run=run)

    @app.get("/control/chat/models")
    def chat_models(project_id: Annotated[str, Query(max_length=40)], _: ControlAuth) -> object:
        return run(lambda: service.models(project_id))

    @app.get("/control/chat/model-suggestion")
    def chat_model_suggestion(project_id: Annotated[str, Query(max_length=40)], _: ControlAuth, task: Task = "QUESTION",
                              context_tokens: Annotated[int, Query(ge=0, le=2_000_000)] = 0,
                              interactive: bool = True) -> object:
        return run(lambda: service.suggest(project_id, task=task, context_tokens=context_tokens, interactive=interactive))

    @app.post("/control/chat/conversations/{conversation_id}/cloud-offer")
    def chat_cloud_offer(conversation_id: str, payload: CloudQuestion, _: ControlAuth) -> object:
        return run(lambda: service.offers.offer(conversation_id, payload.model_dump(mode="json")))

    @app.post("/control/chat/conversations/{conversation_id}/cloud-approval")
    def chat_cloud_approval(conversation_id: str, payload: CloudApproval, _: ControlAuth) -> object:
        request = payload.model_dump(mode="json", exclude={"offer_id", "idempotency_key"})
        return run(lambda: {"message": service.offers.approve(conversation_id, offer_id=payload.offer_id,
                                                              client_key=payload.idempotency_key, request=request)})

    @app.get("/control/chat/conversations")
    def chat_conversations(project_id: Annotated[str, Query(max_length=40)], _: ControlAuth) -> object:
        return run(lambda: {"conversations": service.conversations(project_id)})

    @app.post("/control/chat/conversations")
    def chat_create(payload: NewConversation, _: ControlAuth) -> object:
        return run(lambda: {"conversation": service.create(payload.project_id, payload.title)})

    @app.get("/control/chat/conversations/{conversation_id}")
    def chat_read(conversation_id: str, _: ControlAuth) -> object:
        return run(lambda: service.read(conversation_id))

    @app.delete("/control/chat/conversations/{conversation_id}")
    def chat_delete(conversation_id: str, _: ControlAuth) -> object:
        def delete() -> dict[str, Any]:
            service.delete(conversation_id)
            return {"deleted": conversation_id}

        return run(delete)

    @app.post("/control/chat/conversations/{conversation_id}/messages")
    def chat_ask(conversation_id: str, payload: Question, _: ControlAuth) -> object:
        request = payload.model_dump(mode="json", exclude={"question", "idempotency_key", "pictures"})
        return run(lambda: {"message": service.ask(conversation_id, question=payload.question,
                                                   client_key=payload.idempotency_key, request=request,
                                                   pictures=[str(item) for item in payload.pictures])})

    @app.post("/control/chat/messages/{message_id}/cancel")
    def chat_cancel(message_id: str, _: ControlAuth) -> object:
        return run(lambda: {"message": service.cancel(message_id)})

    @app.post("/control/chat/messages/{message_id}/retry")
    def chat_retry(message_id: str, payload: Retry, _: ControlAuth) -> object:
        request = payload.model.model_dump(mode="json") if payload.model is not None else None
        return run(lambda: {"message": service.retry(message_id, client_key=payload.idempotency_key, request=request)})

    @app.get("/control/chat/messages/{message_id}/stream")
    def chat_stream(message_id: str, _: ControlAuth, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0) -> object:
        run(lambda: {"message": service.message(message_id)})  # an unknown message is a 404, not an empty stream
        return StreamingResponse(follow(service, message_id, offset), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
