# SPDX-License-Identifier: AGPL-3.0-only
"""The routes for pictures in AI Chat, behind the same ``control_auth`` as every chat route.

SESSION SCOPES: a paired browser may attach, see and take back a picture and check whether a model sees one, because it
may already ask the same models the same way. A check of a gateway model is a paid call and stays within the spending
limit, like a question. It may ask for a made picture: only a server on this computer that the owner named and enabled
with the control token can make one.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from pados.chat.service import ChatService
from pados.file_response import file_response
from pados.pictures.contract import PictureRefused
from pados.pictures.intake import read_stream, shown_name
from pados.runtime_plane.image_generation import MAX_PROMPT_CHARS, Size, Wish

Run = Callable[[Callable[[], dict[str, Any]]], dict[str, Any]]


class PictureFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=400)


class PictureWish(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str = Field(max_length=40)
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)
    size: Size = "512x512"


class PictureCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(max_length=40)
    provider_id: str = Field(max_length=40)
    model_ref: str = Field(max_length=300)


def register_picture_routes(app: FastAPI, service: ChatService, *, control_auth: Any, run: Run) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get("/control/chat/picture-files")
    def chat_picture_files(project_id: Annotated[str, Query(max_length=40)], _: ControlAuth) -> object:
        return run(lambda: service.pictures.files(project_id))

    @app.get("/control/chat/picture-files/content", response_class=Response)
    def chat_picture_file_to_turn(project_id: Annotated[str, Query(max_length=40)],
                                  path: Annotated[str, Query(min_length=1, max_length=400)], _: ControlAuth) -> Response:
        """One picture file of the project for the page to draw upright: without metadata except its orientation."""
        found = run(lambda: {"found": service.pictures.file_to_turn(project_id, path)})["found"]
        shown = file_response(shown_name(path), found.picture.media_type, found.picture.sha256, found.picture.data)
        shown.headers["X-PADOS-SOURCE-SHA256"] = found.source_sha256
        return shown

    @app.get("/control/chat/conversations/{conversation_id}/pictures")
    def chat_pictures(conversation_id: str, _: ControlAuth) -> object:
        """Every picture of the conversation, also one that no question used yet."""
        return run(lambda: {"pictures": service.pictures.list(conversation_id)})

    @app.get("/control/chat/picture-makers")
    def chat_picture_makers(project_id: Annotated[str, Query(max_length=40)], _: ControlAuth) -> object:
        return run(lambda: service.pictures.makers(project_id))

    @app.post("/control/chat/conversations/{conversation_id}/made-pictures")
    def chat_picture_make(conversation_id: str, payload: PictureWish, _: ControlAuth) -> object:
        """Answers when the server on this computer has made it, at the latest after the provider's own timeout."""
        wish = Wish(payload.prompt, payload.size)
        return run(lambda: {"picture": service.pictures.make(conversation_id, payload.provider_id, wish)})

    @app.post("/control/chat/conversations/{conversation_id}/pictures")
    async def chat_picture_attach(conversation_id: str, request: Request, _: ControlAuth,
                                  file_name: Annotated[str, Query(min_length=1, max_length=400)],
                                  original_sha256: Annotated[str | None, Query(pattern="^[0-9a-f]{64}$")] = None) -> object:
        """The body is the file itself. It is read no further than the largest picture that is accepted.

        ``original_sha256`` names the file from which the page drew this one."""
        try:
            data = await read_stream(request.stream())
        except PictureRefused as exc:
            raise HTTPException(status_code=exc.status, detail=exc.code) from None
        return await run_in_threadpool(
            run, lambda: {"picture": service.pictures.attach(conversation_id, data, name=file_name,
                                                                   original_sha256=original_sha256)})

    @app.post("/control/chat/conversations/{conversation_id}/picture-files")
    def chat_picture_attach_file(conversation_id: str, payload: PictureFile, _: ControlAuth) -> object:
        return run(lambda: {"picture": service.pictures.attach_file(conversation_id, payload.path)})

    @app.get("/control/chat/pictures/{picture_id}", response_class=Response)
    def chat_picture_read(picture_id: str, _: ControlAuth) -> Response:
        found = run(lambda: {"found": service.pictures.read(picture_id)})["found"]
        return file_response(found.row["name"], found.picture.media_type, found.picture.sha256, found.picture.data)

    @app.post("/control/chat/pictures/{picture_id}/discard")
    def chat_picture_discard(picture_id: str, _: ControlAuth) -> object:
        def discard() -> dict[str, Any]:
            service.pictures.discard(picture_id)
            return {"discarded": picture_id}

        return run(discard)

    @app.post("/control/chat/picture-check")
    def chat_picture_check(payload: PictureCheck, _: ControlAuth) -> object:
        """Shows a made picture to one model that may answer in this project, and keeps whether it saw it."""
        return run(lambda: service.check_pictures(payload.project_id, payload.provider_id, payload.model_ref))
