# SPDX-License-Identifier: AGPL-3.0-only
"""Pictures in a conversation: attached by a person or made by a model, kept with it, and removed with it.

A picture is stored after ``pados.pictures`` rebuilt it, so the copy that is shown is the copy that is sent. It goes
to a model only with the question it was attached to; a later question that is about it needs it attached again. It is
held to the same rules as text: the model must be authorized for the level of the project, and a file the knowledge
base knows under a stricter level is refused, also in the moment before it is sent.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from pados.chat import store
from pados.chat.key_like import is_key_like
from pados.control.product_errors import require_uuid
from pados.pictures.contract import MAX_PICTURES, Picture, PictureRefused, verified
from pados.pictures.intake import Received, list_files, read_file, receive, receive_to_turn, shown_name
from pados.runtime_plane import image_generation
from pados.runtime_plane.calls import CallFailed
from pados.runtime_plane.image_generation import Wish
from pados.runtime_plane.plan import MODEL_NOT_OFFERED

if TYPE_CHECKING:
    from pados.chat.service import ChatService
    from pados.enterprise.classification import DataClassification
    from pados.providers.setup import ProviderSettings
    from pados.runtime_plane.plan import CallPlan

UPLOAD, PROJECT_FILE, MODEL = "UPLOAD", "PROJECT_FILE", "MODEL"
KEPT_AT_MOST, KEPT_BYTES = 40, 64 * 1024 * 1024  # of one conversation
_SHOWN = ("id", "name", "origin", "made_by", "media_type", "width", "height", "size_bytes", "sha256", "source_sha256")


@dataclass(frozen=True)
class Attached:
    """A picture of the conversation, ready to be sent."""

    row: Mapping[str, Any]
    picture: Picture

    @property
    def origin(self) -> dict[str, Any]:
        """How ``still_allowed`` knows it: by the content of the file it came from."""
        return {"document": self.row["name"], "sha256": self.row["source_sha256"]}

    def view(self) -> dict[str, Any]:
        return {key: self.row[key] for key in _SHOWN}


class ChatPictures:
    def __init__(self, service: ChatService) -> None:
        self.service = service

    def files(self, project_id: str) -> dict[str, Any]:
        return list_files(Path(self.service.root_path(project_id)))

    def attach_file(self, conversation_id: str, path: str) -> dict[str, Any]:
        with self.service.sessions() as session:
            project_id = self.service.conversation(session, conversation_id)["project_id"]
        data = self._refusing(lambda: read_file(Path(self.service.root_path(project_id)), path))
        return self.attach(conversation_id, data, name=path, origin=PROJECT_FILE)

    def file_to_turn(self, project_id: str, path: str) -> Received:
        """A project file for the page, which draws it upright and attaches that. The same level check as attaching."""
        with self.service.sessions() as session:
            level = self.service.level(session, project_id)
        data = self._refusing(lambda: read_file(Path(self.service.root_path(project_id)), path))
        found: Received = self._refusing(lambda: receive_to_turn(self.service.settings, data))
        self._check_level(project_id, level, path, found.source_sha256)
        return found

    def _check_level(self, project_id: str, level: Any, name: str, *digests: str) -> None:
        sources = [{"document": name, "sha256": digest} for digest in dict.fromkeys(digests)]
        if not all(self.service.source.still_allowed(project_id, sources, level)):
            self.service.refuse("PICTURE_ABOVE_PROJECT_LEVEL")

    def _refusing(self, act: Any) -> Any:
        try:
            return act()
        except PictureRefused as exc:
            self.service.refuse(exc.code, exc.status)

    def attach(self, conversation_id: str, data: bytes, *, name: str, origin: str = UPLOAD,
               original_sha256: str | None = None) -> dict[str, Any]:
        """Keep the picture with the conversation. The same picture again gives the one that is there.

        ``original_sha256`` is the file from which the page drew this picture. The knowledge base may know that file
        under a stricter level, so both are looked up and the original stays the source."""
        name = shown_name(name)
        if is_key_like(name):
            self.service.refuse("CHAT_KEY_LIKE_TEXT", 422)
        found: Received = self._refusing(lambda: receive(self.service.settings, data))
        return self._keep(conversation_id, replace(found, source_sha256=original_sha256 or found.source_sha256),
                          name=name, origin=origin, drawn_sha256=found.source_sha256)

    def _room(self, session: Session, conversation_id: str, more: int) -> None:
        count, size = store.pictures_kept(session, conversation_id)
        if count >= KEPT_AT_MOST or size + more > KEPT_BYTES:
            self.service.refuse("CHAT_TOO_MANY_PICTURES")

    def _keep(self, conversation_id: str, found: Received, *, name: str, origin: str,
              drawn_sha256: str | None = None, made_by: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.service.sessions() as session:
            conversation = self.service.conversation(session, conversation_id, lock=True)
            level = self.service.level(session, conversation["project_id"])
            self._check_level(conversation["project_id"], level, name, found.source_sha256, drawn_sha256 or found.source_sha256)
            known = store.same_picture(session, conversation["id"], found.picture.sha256, found.source_sha256)
            if known is not None:
                return known
            self._room(session, conversation["id"], len(found.picture.data))
            return store.add_picture(session, conversation["id"], name=name, origin=origin, picture=found.picture,
                                     source_sha256=found.source_sha256, made_by=made_by)

    def list(self, conversation_id: str) -> list[dict[str, Any]]:
        with self.service.sessions() as session:
            return store.list_pictures(session, self.service.conversation(session, conversation_id)["id"])

    # -- made by a model -----------------------------------------------------------------------------------------------
    def makers(self, project_id: str) -> dict[str, Any]:
        """The servers of this computer that may make a picture for this project, or why there is none."""
        with self.service.sessions() as session:
            level = self.service.level(session, project_id)
        found, code = image_generation.usable(self.service.settings, project_id, level)
        return {"code": code, "makers": [{"provider_id": item.provider_id, "model": item.image_model,
                                          "name": item.display_name or item.provider_id} for item in found]}

    def _maker(self, project_id: str, level: DataClassification, provider_id: str) -> tuple[ProviderSettings | None, str]:
        found, code = image_generation.usable(self.service.settings, project_id, level)
        return next((one for one in found if one.provider_id == provider_id), None), code or image_generation.NOT_FOR_PROJECT

    def make(self, conversation_id: str, provider_id: str, wish: Wish) -> dict[str, Any]:
        """Ask one of them. The result is kept like an attached picture and says which model made it from which words."""
        prompt = wish.prompt.strip()
        if not prompt or is_key_like(prompt):
            self.service.refuse("CHAT_KEY_LIKE_TEXT" if prompt else "PICTURE_WISH_EMPTY", 422)
        with self.service.sessions() as session:
            conversation = self.service.conversation(session, conversation_id)
            level = self.service.level(session, conversation["project_id"])
            self._room(session, conversation["id"], 0)
        item, code = self._maker(conversation["project_id"], level, provider_id)
        if item is None:
            self.service.refuse(code)

        def still_there() -> None:
            """The rules of the moment it leaves: the level of the project may have been raised while it waited."""
            with self.service.sessions() as session:
                level_now = self.service.level(session, conversation["project_id"])
            now, code = self._maker(conversation["project_id"], level_now, provider_id)
            if now is None:
                raise CallFailed(code)
            if (now.endpoint, now.image_model) != (item.endpoint, item.image_model):
                raise CallFailed(MODEL_NOT_OFFERED)

        try:
            picture, raw = image_generation.make(item, replace(wish, prompt=prompt), book=self.service.book,
                                                 before_send=still_there)
        except CallFailed as exc:
            self.service.refuse(exc.code, 502)
        received = Received(picture, hashlib.sha256(raw).hexdigest())
        made_by = {"provider_id": item.provider_id, "model": item.image_model, "prompt": prompt, "size": wish.size}
        name = f"made-by-a-model-{received.source_sha256[:8]}{'.png' if picture.media_type == 'image/png' else '.jpg'}"
        return self._keep(conversation_id, received, name=name, origin=MODEL, made_by=made_by)

    def read(self, picture_id: str) -> Attached:
        with self.service.sessions() as session:
            row = store.picture(session, require_uuid(picture_id))
        if row is None:
            self.service.refuse("PICTURE_NOT_FOUND", 404)
        return self._ready(row)

    def _ready(self, row: Mapping[str, Any]) -> Attached:
        return Attached(row, self._refusing(lambda: verified(bytes(row["data"]), row["sha256"])))

    def discard(self, picture_id: str) -> None:
        """Take back a picture that no question used. One that was asked about stays, as the question does."""
        with self.service.sessions() as session:
            row = store.picture(session, require_uuid(picture_id))
            if row is None:
                self.service.refuse("PICTURE_NOT_FOUND", 404)
            self.service.conversation(session, row["conversation_id"], lock=True)
            if store.picture_used(session, row["conversation_id"], row["id"]):
                self.service.refuse("PICTURE_IS_PART_OF_A_QUESTION")
            store.delete_picture(session, row["id"])

    def load(self, conversation_id: str, picture_ids: Sequence[str]) -> tuple[Attached, ...]:
        wanted = [require_uuid(item) for item in dict.fromkeys(picture_ids)]
        if len(wanted) > MAX_PICTURES:
            self.service.refuse("PICTURE_TOO_MANY", 422)
        found = []
        with self.service.sessions() as session:
            for picture_id in wanted:
                row = store.picture(session, picture_id)
                if row is None or row["conversation_id"] != conversation_id:
                    self.service.refuse("PICTURE_NOT_FOUND", 404)
                found.append(row)
        return tuple(self._ready(row) for row in found)

    # -- which models --------------------------------------------------------------------------------------------------
    def check_model(self, plan: CallPlan, pictures: Sequence[Attached]) -> None:
        code = self.service.vision.of_plan(plan).refusal if pictures else None
        if code is not None:
            self.service.refuse(code)

    def seeing(self, plans: Iterable[CallPlan], pictures: Sequence[Attached]) -> Iterable[CallPlan]:
        return (plan for plan in plans if not pictures or self.service.vision.of_plan(plan).supported)


def ids_of(question: Mapping[str, Any]) -> list[str]:
    """The pictures a saved question was asked with."""
    return [str(item["id"]) for item in (question.get("context") or {}).get("pictures") or ()]
