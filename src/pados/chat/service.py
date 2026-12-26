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
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from typing import Any, NoReturn
from uuid import uuid4

import psutil  # type: ignore[import-untyped]
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from pados.chat import continuation, store
from pados.chat.cloud_offers import Build, CloudOffers
from pados.chat.context import OFF, ContextSource, ProjectMarkdownSource
from pados.chat.escalation import Approval, content_digest
from pados.chat.generation import Generation, record_lost_call
from pados.chat.history import Turn, sendable, traceable, turns_of
from pados.chat.key_like import is_key_like
from pados.chat.knowledge_source import Knowledge, KnowledgeSource, ProjectSources
from pados.chat.pictures import Attached, ChatPictures, ids_of
from pados.chat.prompt import Prompt, QuestionTooLong, build_prompt
from pados.config import Settings
from pados.control.product_errors import require_uuid
from pados.enterprise.classification import DataClassification, parse_classification
from pados.logging_config import get_logger
from pados.providers.execution_binding import ExecutionBindingRefused
from pados.providers.setup import SetupError
from pados.runtime_plane.capacity import reservation_book
from pados.runtime_plane.calls import CallFailed
from pados.runtime_plane.plan import CallPlan, ModelPlanner
from pados.runtime_plane.process_start import process_start
from pados.runtime_plane.reservations import ReservationBook, process_alive
from pados.runtime_plane.spending_guard import SpendingGuard
from pados.runtime_plane.suggestion import ModelSuggester
from pados.runtime_plane.usage import UsageRecord, record_usage
from pados.runtime_plane.vision import VisionBook

SessionScope = Callable[[Settings], AbstractContextManager[Session]]
_LOG = get_logger("pados.chat.service")
DISCLAIMER = "UNVERIFIED_MODEL_OUTPUT"


class ChatRefused(Exception):
    def __init__(self, code: str, status: int = 409, reasons: tuple[str, ...] = ()) -> None:
        super().__init__(code)
        self.code, self.status, self.reasons = code, status, reasons


class _AlreadyThere(Exception):
    def __init__(self, conversation_id: str) -> None:
        super().__init__(conversation_id)
        self.conversation_id = conversation_id


def _identity() -> tuple[int, float]:
    return os.getpid(), process_start(psutil.Process())


class ChatService:
    def __init__(self, settings: Settings, session_scope: SessionScope, *, planner: ModelPlanner | None = None,
                 source: ContextSource | None = None, knowledge: Knowledge | None = None,
                 book: ReservationBook | None = None, vision: VisionBook | None = None) -> None:
        self.settings = settings
        self._scope = session_scope
        self.planner = planner or ModelPlanner(settings)
        files = ProjectMarkdownSource(self.root_path)
        self.source: ContextSource = source or (
            files if knowledge is None else ProjectSources(files, KnowledgeSource(knowledge)))
        self.book = book or reservation_book(settings)
        self.spending = SpendingGuard(settings, self.sessions)
        self.vision = vision or VisionBook(settings)
        self.pictures = ChatPictures(self)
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

    def root_path(self, project_id: str) -> str:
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
            options = self._with_sight(self.planner.options(project_id=project["id"], classification=level))
        except ExecutionBindingRefused as exc:
            raise ChatRefused(exc.refusal.code, 503) from None
        except SetupError as exc:
            raise ChatRefused(exc.code, exc.status) from None
        return {"classification": level.value, "models": options}

    def _with_sight(self, options: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Each usable model with what is known about it and pictures; the others are not asked."""
        entries = {item.provider_id: item for item in self.planner.providers()} if any(o["usable"] for o in options) else {}
        return [{**option, "pictures": self.vision.of(entries[option["provider_id"]], option["model"],
                                                      option["model_ref"]).view()
                 if option["usable"] and option["provider_id"] in entries else None} for option in options]

    def check_pictures(self, project_id: str, provider_id: str, model_ref: str) -> dict[str, Any]:
        """Send a made picture to one model that may answer in this project and keep whether it saw it."""
        with self.sessions() as session:
            project = self._project(session, project_id)
        plan = self._plan({"provider_id": provider_id, "model_ref": model_ref}, project["id"], self._classification(project))
        try:
            return {"pictures": self.vision.check(plan, book=self.book, spending=self.spending, project_id=project["id"],
                                                  used=self._record_check,
                                                  before_send=lambda: self._recheck(project["id"], plan)).view()}
        except CallFailed as exc:
            raise ChatRefused(exc.code, 502) from None

    def _record_check(self, record: UsageRecord) -> None:
        try:
            with self.sessions() as session:
                record_usage(session, record)
        except SQLAlchemyError as exc:
            _LOG.warning("usage.not_recorded", purpose=record.purpose, error=type(exc).__name__)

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
        return {"conversation": found, "full": len(messages) + 2 > store.MAX_MESSAGES,
                "messages": [self._shown(item, usage.get(item["id"])) for item in messages]}

    def _shown(self, item: dict[str, Any], usage: dict[str, Any] | None = None) -> dict[str, Any]:
        live = self._live.get(item["id"]) if item["state"] in store.ACTIVE else None
        content = live.text if live is not None else item["content"]
        # ``length`` is where a stream continues; the browser must not count characters itself (UTF-16).
        state = live.state if live is not None and live.state in store.ACTIVE else item["state"]
        return {**item, "state": state, "content": content, "length": len(content), "usage": usage,
                "label": DISCLAIMER if item["role"] == "assistant" or continuation.kind_of(item) else None}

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
                       question_id: str | None, approval: Approval, pictures: Sequence[str] = ()) -> dict[str, Any]:
        """One question to the cloud model of an approved offer; only ``CloudOffers.approve`` calls this."""
        return self._start(conversation_id, client_key=client_key, request=request, question=question,
                           question_id=question_id, approval=approval, pictures=pictures)

    def ask(self, conversation_id: str, *, question: str, client_key: str, request: dict[str, Any],
            pictures: Sequence[str] = ()) -> dict[str, Any]:
        """Save the question and start its answer. ``request`` holds provider_id, model_ref, mode, documents, fallback;
        ``pictures`` are ids of pictures attached to this conversation."""
        self.check_question(question)
        return self._start(conversation_id, client_key=client_key, request=request, question=question, question_id=None,
                           pictures=pictures)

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
        if continuation.kind_of(asked):
            return self._summarize_again(asked, client_key, request or found["request"])
        return self._start(found["conversation_id"], client_key=client_key, request=request or found["request"],
                           question=asked["content"], question_id=asked["id"], pictures=ids_of(asked))

    def builder(self, project_id: str, messages: list[dict[str, Any]], question_id: str | None, question: str,
                request: dict[str, Any], pictures: tuple[Attached, ...] = ()) -> Build:
        """Makes the prompt for a plan: each plan has its own window and its own permission for earlier turns. An offer
        for a cloud model and the call itself both come from here, so what is shown is what is sent."""
        summary, turns = continuation.carried(messages), turns_of(messages, before=question_id)
        first = [summary] if summary is not None else []

        def build(chosen: CallPlan) -> Prompt:
            kept, held = sendable([*first, *turns], self.source, project_id, chosen.classification)
            kept, unknown = traceable(kept) if chosen.bound is None else (kept, 0)
            return build_prompt(question=question, summary=kept[0] if first and kept else None,
                                turns=kept[len(first):], held_turns=held, unknown_turns=unknown, window=chosen.context_window,
                                max_output=chosen.max_output_tokens, project_id=project_id,
                                mode=request.get("mode") or OFF, documents=tuple(request.get("documents") or ()),
                                knowledge_documents=tuple(request.get("knowledge_documents") or ()),
                                classification=chosen.classification, retrieve=self.source.retrieve, pictures=pictures)

        return build

    def _start(self, conversation_id: str, *, client_key: str, request: dict[str, Any], question: str,
               question_id: str | None, approval: Approval | None = None, pictures: Sequence[str] = ()) -> dict[str, Any]:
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
            if continuation.is_draft(continuation.carrier_of(messages)):
                raise ChatRefused("CHAT_SUMMARY_NOT_USED")
        shown = self.pictures.load(found["id"], pictures)
        plan = self._plan(request, found["project_id"], level)
        self.pictures.check_model(plan, shown)
        build = self.builder(found["project_id"], messages, question_id, question, request, shown)
        try:
            prompt = build(plan)
        except QuestionTooLong as exc:
            raise ChatRefused(exc.code, 422) from None
        if approval is not None and content_digest(prompt) != approval.content:
            raise ChatRefused("CLOUD_OFFER_CHANGED")
        message_id = str(uuid4())
        generation = Generation(message_id, found["project_id"], plan, prompt, build,
                                lambda failed: self.pictures.seeing(
                                    self._fallbacks(failed, found["project_id"], request), shown),
                                self.sessions, self.book, self._still_permitted, self.spending,
                                approved=approval.cost if approval is not None else None)
        try:
            self._begin(generation, lambda: self._save(message_id, found["id"], client_key, request, question, question_id,
                                                       plan, prompt, approval, shown))
        except ChatRefused:
            if (known := self._same_request(found["id"], client_key)) is None:
                raise
            return self.message(known)
        return self.message(message_id)

    def _begin(self, generation: Generation, save: Callable[[], None]) -> None:
        """Save the answer's row, then start its thread; in between, a reader must not take it for abandoned."""
        self._starting.add(generation.message_id)
        try:
            save()
            self._launch(generation)
        finally:
            self._starting.discard(generation.message_id)

    # -- going on in a new conversation -------------------------------------------------------------------------------
    def continue_in_new(self, conversation_id: str, *, client_key: str, title: str,
                        request: dict[str, Any] | None) -> dict[str, Any]:
        """A new conversation that waits for its summary. ``request`` names the model that drafts it; without one, the
        draft is the last questions and answers. This conversation stays as it is."""
        if is_key_like(title):
            raise ChatRefused("CHAT_KEY_LIKE_TEXT", 422)
        with self.sessions() as session:
            source = self.conversation(session, conversation_id)
            if (known := store.continuation_for_key(session, source["id"], client_key)) is not None:
                return {"conversation": self.conversation(session, known)}
            if self._settle(session, source["id"]):
                raise ChatRefused("CHAT_ANSWER_IN_PROGRESS")
            level = self._classification(self._project(session, source["project_id"]))
            turns = continuation.whole_conversation(store.messages(session, source["id"]))
        kept, _ = sendable(turns, self.source, source["project_id"],
                           continuation.strictest((turn.level for turn in turns), level))
        if not kept:
            raise ChatRefused("CHAT_NOTHING_TO_CONTINUE")
        planned = self._summary_plan(turns, source["project_id"], level, request) if request is not None else None
        carrier = continuation.draft(kept, source=source, key=client_key, floor=level,
                                     method=continuation.MODEL if planned else continuation.LAST_TURNS)
        made, message_id = {"id": ""}, str(uuid4())

        def save() -> None:
            with self.sessions() as session:
                self.conversation(session, source["id"], lock=True)  # two tabs with one key make one conversation
                if (known := store.continuation_for_key(session, source["id"], client_key)) is not None:
                    raise _AlreadyThere(known)
                made.update(store.create_conversation(session, source["project_id"], title.strip()))
                question = store.add_carrier(session, made["id"], carrier)
                if planned is not None and request is not None:
                    store.add_answer(session, made["id"], message_id=message_id, question_id=question, request=request,
                                     model=planned[0].view(), context=planned[1].context, owner=self._owner)

        try:
            if planned is None:
                save()
            else:
                self._begin(self._summary_generation(message_id, source["project_id"], *planned), save)
        except _AlreadyThere as exc:
            made["id"] = exc.conversation_id
        with self.sessions() as session:
            return {"conversation": self.conversation(session, made["id"])}

    def _summary_plan(self, turns: list[Turn], project_id: str, level: DataClassification,
                      request: dict[str, Any]) -> tuple[CallPlan, Prompt]:
        plan = self._plan(request, project_id, level)
        if plan.bound is None:  # a whole conversation goes to a model on this computer only
            raise ChatRefused("CHAT_SUMMARY_NEEDS_LOCAL_MODEL")
        kept, held = sendable(turns, self.source, project_id, plan.classification)
        if not kept:
            raise ChatRefused("CHAT_NOTHING_TO_CONTINUE")
        try:
            return plan, continuation.summary_prompt(kept, held=held, window=plan.context_window,
                                                     max_output=plan.max_output_tokens, classification=plan.classification)
        except QuestionTooLong:
            raise ChatRefused("CHAT_QUESTION_TOO_LONG", 422) from None

    def _summary_generation(self, message_id: str, project_id: str, plan: CallPlan, prompt: Prompt) -> Generation:
        """Never another model: the person chose this one for this text, and can go on without any."""
        return Generation(message_id, project_id, plan, prompt, lambda _: prompt, lambda _: (), self.sessions, self.book,
                          self._still_permitted, self.spending)

    def _summarize_again(self, carrier: dict[str, Any], client_key: str, request: dict[str, Any]) -> dict[str, Any]:
        with self.sessions() as session:
            if (known := store.answer_for_key(session, carrier["conversation_id"], client_key)) is not None:
                return self.message(known)
            if not continuation.is_draft(carrier):
                raise ChatRefused("CHAT_SUMMARY_ALREADY_USED")
            if self._settle(session, carrier["conversation_id"]):
                raise ChatRefused("CHAT_ANSWER_IN_PROGRESS")
            if len(store.messages(session, carrier["conversation_id"])) + 2 > store.MAX_MESSAGES:
                raise ChatRefused("CHAT_CONVERSATION_FULL")
            source = self.conversation(session, carrier["context"]["from"])
            level = self._classification(self._project(session, source["project_id"]))
            turns = continuation.whole_conversation(store.messages(session, source["id"]))
        plan, prompt = self._summary_plan(turns, source["project_id"], level, request)
        message_id = str(uuid4())
        self._begin(self._summary_generation(message_id, source["project_id"], plan, prompt),
                    lambda: self._save(message_id, carrier["conversation_id"], client_key, request, "", carrier["id"],
                                       plan, prompt, None))
        return self.message(message_id)

    def use_summary(self, conversation_id: str, *, text: str, method: str) -> dict[str, Any]:
        """The text a person read and perhaps changed becomes the start of the conversation, once."""
        text = text.strip()
        if not text:
            raise ChatRefused("CHAT_SUMMARY_EMPTY", 422)
        if is_key_like(text):
            raise ChatRefused("CHAT_KEY_LIKE_TEXT", 422)
        with self.sessions() as session:
            found = self.conversation(session, conversation_id, lock=True)
            if self._settle(session, found["id"]):
                raise ChatRefused("CHAT_ANSWER_IN_PROGRESS")
            messages = store.messages(session, found["id"])
            carrier = continuation.carrier_of(messages)
            if carrier is None:
                raise ChatRefused("CHAT_SUMMARY_NOT_FOUND", 404)
            if continuation.is_draft(carrier):
                drafts = [item for item in messages if item["reply_to"] == carrier["id"]]
                store.use_carrier(session, carrier["id"], content=text,
                                  context=continuation.used(carrier, drafts, text, method))
            elif carrier["content"] != text:
                raise ChatRefused("CHAT_SUMMARY_ALREADY_USED")
        return self.read(conversation_id)

    def _still_permitted(self, project_id: str, plan: CallPlan, prompt: Prompt) -> bool:
        """Asked again right before the text leaves: an answer can wait in the queue while a person raises the level of
        the project or of a document, or removes the document. What changed about the model has its own code."""
        try:
            with self.sessions() as session:
                level = self._classification(self._project(session, project_id))
        except ChatRefused:
            return False
        if not plan.classification.permits(level) or not all(
                self.source.still_allowed(project_id, list(prompt.origins), plan.classification)):
            return False
        self._recheck(project_id, plan)
        return True

    def _recheck(self, project_id: str, plan: CallPlan) -> None:
        """Raises ``CallFailed`` when the model may not be used any more."""
        try:
            self.planner.recheck(plan, project_id=project_id)
        except ExecutionBindingRefused as exc:
            raise CallFailed(exc.refusal.code) from None
        except SetupError as exc:
            raise CallFailed(exc.code) from None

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
              question_id: str | None, plan: CallPlan, prompt: Prompt, approval: Approval | None,
              pictures: Sequence[Attached] = ()) -> None:
        try:
            with self.sessions() as session:
                self.conversation(session, conversation_id, lock=True)
                context = {"pictures": [item.view() for item in pictures]} if pictures else None
                if not store.pictures_there(session, conversation_id, [item.row["id"] for item in pictures]):
                    raise ChatRefused("PICTURE_NOT_FOUND", 404)  # taken back in another tab since it was read
                asked = question_id or store.add_question(session, conversation_id, question, client_key, context)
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

