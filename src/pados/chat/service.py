# SPDX-License-Identifier: AGPL-3.0-only
"""What a person can do in AI Chat: ask, stop, ask again, read, and remove a conversation.

NO SIDE EFFECTS. A conversation is sent to a model as text and its answer is stored as text. This package offers the
model no tool, parses no command out of an answer and calls no work, approval, memory or document writer, so an
instruction hidden in a project document has nothing to trigger. Work starts only when a person creates a work request.

WHO MAY SEE WHAT. The project's classification decides. An unknown classification refuses; otherwise only a model that
is authorized for this project and this classification can be chosen, and only such a model can be a fallback.
"""
from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from typing import Any, NoReturn
from uuid import uuid4

import psutil  # type: ignore[import-untyped]
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pados.chat import store
from pados.chat.cloud_offers import Build, CloudOffers
from pados.chat.context import OFF, ContextSource, ProjectMarkdownSource
from pados.chat.escalation import Approval, content_digest
from pados.chat.generation import Generation, record_lost_call
from pados.chat.history import Turn, sendable, turns_of
from pados.chat.key_like import is_key_like
from pados.chat.knowledge_source import Knowledge, KnowledgeSource, ProjectSources
from pados.chat.prompt import Prompt, QuestionTooLong, build_prompt
from pados.config import Settings
from pados.control.product_errors import require_uuid
from pados.enterprise.classification import DataClassification, parse_classification
from pados.providers.execution_binding import ExecutionBindingRefused
from pados.providers.setup import SetupError
from pados.runtime_plane.capacity import reservation_book
from pados.runtime_plane.plan import CallPlan, ModelPlanner
from pados.runtime_plane.reservations import ReservationBook, process_alive
from pados.runtime_plane.spending_guard import SpendingGuard
from pados.runtime_plane.suggestion import ModelSuggester

SessionScope = Callable[[Settings], AbstractContextManager[Session]]
DISCLAIMER = "UNVERIFIED_MODEL_OUTPUT"


class ChatRefused(Exception):
    def __init__(self, code: str, status: int = 409, reasons: tuple[str, ...] = ()) -> None:
        super().__init__(code)
        self.code, self.status, self.reasons = code, status, reasons


def _identity() -> tuple[int, float]:
    return os.getpid(), float(psutil.Process().create_time())


class ChatService:
    def __init__(self, settings: Settings, session_scope: SessionScope, *, planner: ModelPlanner | None = None,
                 source: ContextSource | None = None, knowledge: Knowledge | None = None,
                 book: ReservationBook | None = None) -> None:
        self.settings = settings
        self._scope = session_scope
        self.planner = planner or ModelPlanner(settings)
        files = ProjectMarkdownSource(self._root_path)
        self.source: ContextSource = source or (
            files if knowledge is None else ProjectSources(files, KnowledgeSource(knowledge)))
        self.book = book or reservation_book(settings)
        self.spending = SpendingGuard(settings, self.sessions)
        self.offers = CloudOffers(self)
        self._live: dict[str, Generation] = {}
        self._starting: set[str] = set()  # saved, but its thread is not running yet
        self._lock = threading.Lock()
        self._owner = _identity()

    def sessions(self) -> AbstractContextManager[Session]:
        return self._scope(self.settings)

    # -- reading ------------------------------------------------------------------------------------------------------
    def _project(self, session: Session, project_id: str) -> dict[str, Any]:
        found = store.project(session, require_uuid(project_id))
        if found is None:
            raise ChatRefused("PROJECT_NOT_FOUND", 404)
        return found

    def _root_path(self, project_id: str) -> str:
        with self.sessions() as session:
            return str(self._project(session, project_id)["root_path"])

    @staticmethod
    def _classification(project: dict[str, Any]) -> DataClassification:
        try:
            return parse_classification(project["classification"])
        except ValueError:
            raise ChatRefused("PROJECT_CLASSIFICATION_UNKNOWN") from None

    @staticmethod
    def refuse(code: str, status: int = 409) -> NoReturn:
        raise ChatRefused(code, status)

    def level(self, session: Session, project_id: str) -> DataClassification:
        return self._classification(self._project(session, project_id))

    def conversation(self, session: Session, conversation_id: str, *, lock: bool = False) -> dict[str, Any]:
        found = store.conversation(session, require_uuid(conversation_id), lock=lock)
        if found is None:
            raise ChatRefused("CONVERSATION_NOT_FOUND", 404)
        return found

    def _writing(self, message_id: str) -> bool:
        if message_id in self._starting:  # looked at first: a started answer enters _live before it leaves _starting
            return True
        live = self._live.get(message_id)
        return (live is not None and live.state in store.ACTIVE)

    def _settle(self, session: Session, conversation_id: str) -> bool:
        """Mark answers whose writer is gone; True while one is really being written."""
        busy = False
        for item in store.active(session, conversation_id):
            pid, created = item["owner_pid"], item["owner_created"]
            mine = (pid, created) == self._owner
            alive = self._writing(item["id"]) if mine else pid is not None and process_alive(pid, created)
            if alive:
                busy = True
            elif (lost := store.interrupt(session, item["id"])) is not None:
                record_lost_call(session, item["id"], **lost)
        return busy

    def models(self, project_id: str) -> dict[str, Any]:
        with self.sessions() as session:
            project = self._project(session, project_id)
        level = self._classification(project)
        try:
            options = self.planner.options(project_id=project["id"], classification=level)
        except ExecutionBindingRefused as exc:
            raise ChatRefused(exc.refusal.code, 503) from None
        except SetupError as exc:
            raise ChatRefused(exc.code, exc.status) from None
        return {"classification": level.value, "models": options}

    def suggest(self, project_id: str, *, task: str, context_tokens: int, interactive: bool) -> dict[str, Any]:
        """Which model on this computer suits this kind of question, with the reasons. The person chooses."""
        with self.sessions() as session:
            project = self._project(session, project_id)
        try:
            return ModelSuggester(self.settings, self.planner).suggest(
                project_id=project["id"], classification=self._classification(project), task=task,
                context_tokens=context_tokens, interactive=interactive)
        except ExecutionBindingRefused as exc:
            raise ChatRefused(exc.refusal.code, 503) from None
        except SetupError as exc:
            raise ChatRefused(exc.code, exc.status) from None

    def conversations(self, project_id: str) -> list[dict[str, Any]]:
        with self.sessions() as session:
            return store.conversations(session, self._project(session, project_id)["id"])

    def read(self, conversation_id: str) -> dict[str, Any]:
        with self.sessions() as session:
            found = self.conversation(session, conversation_id)
            self._settle(session, found["id"])
            messages = store.messages(session, found["id"])
            usage = store.usage_of(session, [item["id"] for item in messages])
        return {"conversation": found, "messages": [self._shown(item, usage.get(item["id"])) for item in messages]}

    def _shown(self, item: dict[str, Any], usage: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._live.get(item["id"]) if item["state"] in store.ACTIVE else None
        content = live.text if live is not None else item["content"]
        # ``length`` is where a stream continues; the browser must not count characters itself (UTF-16).
        state = live.state if live is not None and live.state in store.ACTIVE else item["state"]
        return {**item, "state": state, "content": content, "length": len(content), "usage": usage,
                "label": DISCLAIMER if item["role"] == "assistant" else None}

    def message(self, message_id: str) -> dict[str, Any]:
        with self.sessions() as session:
            found = store.message(session, require_uuid(message_id))
            if found is None:
                raise ChatRefused("MESSAGE_NOT_FOUND", 404)
            if found["state"] in store.ACTIVE:
                self._settle(session, found["conversation_id"])
                found = store.message(session, found["id"]) or found
            usage = store.usage_of(session, [found["id"]])
        return self._shown({k: v for k, v in found.items() if k != "request"}, usage.get(found["id"]))

    # -- conversations ------------------------------------------------------------------------------------------------
    def create(self, project_id: str, title: str) -> dict[str, Any]:
        if is_key_like(title):
            raise ChatRefused("CHAT_KEY_LIKE_TEXT", 422)
        with self.sessions() as session:
            return store.create_conversation(session, self._project(session, project_id)["id"], title.strip())

    def delete(self, conversation_id: str) -> None:
        with self.sessions() as session:
            found = self.conversation(session, conversation_id, lock=True)
            if self._settle(session, found["id"]):
                raise ChatRefused("CHAT_ANSWER_IN_PROGRESS")
            store.delete_conversation(session, found["id"])

    # -- asking -------------------------------------------------------------------------------------------------------
    @staticmethod
    def check_question(question: str) -> None:
        if not question.strip():
            raise ChatRefused("CHAT_QUESTION_EMPTY", 422)
        if is_key_like(question):
            raise ChatRefused("CHAT_KEY_LIKE_TEXT", 422)

    def answered(self, conversation_id: str, client_key: str) -> dict[str, Any] | None:
        with self.sessions() as session:
            found = self.conversation(session, conversation_id)
        known = self._same_request(found["id"], client_key)
        return None if known is None else self.message(known)

    def start_approved(self, conversation_id: str, *, client_key: str, request: dict[str, Any], question: str,
                       question_id: str | None, approval: Approval) -> dict[str, Any]:
        """One question to the cloud model of an approved offer; only ``CloudOffers.approve`` calls this."""
        return self._start(conversation_id, client_key=client_key, request=request, question=question,
                           question_id=question_id, approval=approval)

    def ask(self, conversation_id: str, *, question: str, client_key: str, request: dict[str, Any]) -> dict[str, Any]:
        """Save the question and start its answer. ``request`` holds provider_id, model_ref, mode, documents, fallback."""
        self.check_question(question)
        return self._start(conversation_id, client_key=client_key, request=request, question=question, question_id=None)

    def retry(self, message_id: str, *, client_key: str, request: dict[str, Any] | None = None) -> dict[str, Any]:
        """A new answer to the same question. The earlier answer stays as it is."""
        with self.sessions() as session:
            found = store.message(session, require_uuid(message_id))
            if found is None or found["role"] != "assistant":
                raise ChatRefused("MESSAGE_NOT_FOUND", 404)
            if request is None and (found["model"] or {}).get("escalation"):
                raise ChatRefused("CLOUD_APPROVAL_NEEDED")  # an approval covered the earlier call only
            asked = store.message(session, found["reply_to"])
        assert asked is not None
        return self._start(found["conversation_id"], client_key=client_key, request=request or found["request"],
                           question=asked["content"], question_id=asked["id"])

    def builder(self, project_id: str, turns: list[Turn], question: str, request: dict[str, Any]) -> Build:
        """Makes the prompt for a plan: each plan has its own window and its own permission for earlier turns."""
        def build(chosen: CallPlan) -> Prompt:
            kept, held = sendable(turns, self.source, project_id, chosen.classification)
            return build_prompt(question=question, turns=kept, held_turns=held, window=chosen.context_window,
                                max_output=chosen.max_output_tokens, project_id=project_id,
                                mode=request.get("mode") or OFF, documents=tuple(request.get("documents") or ()),
                                classification=chosen.classification, retrieve=self.source.retrieve)

        return build

    def _start(self, conversation_id: str, *, client_key: str, request: dict[str, Any], question: str,
               question_id: str | None, approval: Approval | None = None) -> dict[str, Any]:
        with self.sessions() as session:
            found = self.conversation(session, conversation_id)
            if (known := store.answer_for_key(session, found["id"], client_key)) is not None:
                return self.message(known)
            if self._settle(session, found["id"]):
                raise ChatRefused("CHAT_ANSWER_IN_PROGRESS")
            level = self._classification(self._project(session, found["project_id"]))
            messages = store.messages(session, found["id"])
            if len(messages) + 2 > store.MAX_MESSAGES:  # beyond it, the sources of the oldest answers could not be checked
                raise ChatRefused("CHAT_CONVERSATION_FULL")
            turns = turns_of(messages, before=question_id)
        plan = self._plan(request, found["project_id"], level)
        build = self.builder(found["project_id"], turns, question, request)
        try:
            prompt = build(plan)
        except QuestionTooLong:
            raise ChatRefused("CHAT_QUESTION_TOO_LONG", 422) from None
        if approval is not None and content_digest(prompt) != approval.content:
            raise ChatRefused("CLOUD_OFFER_CHANGED")
        message_id = str(uuid4())
        self._starting.add(message_id)
        try:
            self._save(message_id, found["id"], client_key, request, question, question_id, plan, prompt, approval)
            self._launch(Generation(message_id, found["project_id"], plan, prompt, build,
                                    lambda failed: self._fallbacks(failed, found["project_id"], request),
                                    self.sessions, self.book, self._still_permitted, self.spending))
        except ChatRefused:
            if (known := self._same_request(found["id"], client_key)) is None:
                raise
            return self.message(known)
        finally:
            self._starting.discard(message_id)
        return self.message(message_id)

    def _still_permitted(self, project_id: str, plan: CallPlan, prompt: Prompt) -> bool:
        """Asked again right before the text leaves: an answer can wait in the queue while a person raises the level of
        the project or of a document, or removes the document."""
        try:
            with self.sessions() as session:
                level = self._classification(self._project(session, project_id))
        except ChatRefused:
            return False
        return plan.classification.permits(level) and all(
            self.source.still_allowed(project_id, list(prompt.origins), plan.classification))

    def _plan(self, request: dict[str, Any], project_id: str, level: DataClassification) -> CallPlan:
        try:
            candidate = self.planner.find(request["provider_id"], request["model_ref"])
            return self.planner.plan(candidate, project_id=project_id, classification=level)
        except ExecutionBindingRefused as exc:
            raise ChatRefused(exc.refusal.code, 409, tuple(exc.refusal.reasons)) from None
        except SetupError as exc:
            raise ChatRefused(exc.code, exc.status) from None

    def _fallbacks(self, failed: CallPlan, project_id: str, request: dict[str, Any]) -> Iterable[CallPlan]:
        """Nothing unless the person allowed it, and never from this computer to a gateway: that is their choice."""
        if not request.get("fallback"):
            return
        for plan in self.planner.fallbacks(failed, project_id=project_id):
            if plan.bound is not None or failed.bound is None:
                yield plan

    def _save(self, message_id: str, conversation_id: str, client_key: str, request: dict[str, Any], question: str,
              question_id: str | None, plan: CallPlan, prompt: Prompt, approval: Approval | None) -> None:
        try:
            with self.sessions() as session:
                self.conversation(session, conversation_id, lock=True)
                asked = question_id or store.add_question(session, conversation_id, question, client_key)
                store.add_answer(session, conversation_id, message_id=message_id, question_id=asked, request=request,
                                 model={**plan.view(), **({"escalation": approval.view()} if approval else {})},
                                 context=prompt.context, owner=self._owner,
                                 client_key=client_key if question_id else None)
        except IntegrityError:  # another request was faster: one answer at a time, one question per key
            raise ChatRefused("CHAT_ANSWER_IN_PROGRESS") from None

    def _same_request(self, conversation_id: str, client_key: str) -> str | None:
        with self.sessions() as session:
            return store.answer_for_key(session, conversation_id, client_key)

    def _launch(self, generation: Generation) -> None:
        with self._lock:
            self._live = {key: item for key, item in self._live.items() if item.state in store.ACTIVE}
            self._live[generation.message_id] = generation
        generation.start()

    def cancel(self, message_id: str) -> dict[str, Any]:
        """Ask the writer to stop, in this process at once and in another one at its next save."""
        with self.sessions() as session:
            if store.message(session, require_uuid(message_id)) is None:
                raise ChatRefused("MESSAGE_NOT_FOUND", 404)
            store.request_cancel(session, message_id)
        live = self._live.get(message_id)
        if live is not None:
            live.cancel.cancel()
        return self.message(message_id)

    def live(self, message_id: str) -> Generation | None:
        return self._live.get(message_id)

