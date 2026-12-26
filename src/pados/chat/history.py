# SPDX-License-Identifier: AGPL-3.0-only
"""Which earlier answers may be sent again.

An answer can repeat its sources word for word, so it is judged by them, every time a prompt is built: by the level the
answer was written under, and by what its documents are now. From the first answer that may not be sent on, nothing is
sent, because a later answer can repeat an earlier one. The reader still sees the whole conversation.

ORIGINS. An answer can also repeat an answer that it was given as history. So each answer is stored with the origins of
everything it was given (``context.origins``), and not with its own sources only: an earlier answer may be replaced by a
new one, or be left out, and its document would be forgotten. Answers from before this was stored have no such list
(``origins_known`` is missing). For a model on this computer they are judged by every source that the conversation had
at that time, which is never too few. They are not sent to a cloud, nor is anything after them.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pados.chat.context import ContextSource
from pados.chat.key_like import is_key_like
from pados.enterprise.classification import DataClassification, parse_classification

_IN_HISTORY = ("COMPLETE", "TRUNCATED")


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str
    level: str | None = None  # the classification the answer was written under
    sources: Sequence[Mapping[str, Any]] = field(default=())  # its own and those it inherited
    known: bool = field(default=True, compare=False)  # whether ``sources`` is what was recorded, or had to be collected


def sources_of(turns: Iterable[Turn]) -> list[dict[str, Any]]:
    """What must still be allowed whenever a text made from these turns is sent: each document once, without its text."""
    return _once(item for turn in turns for item in turn.sources)


def _once(sources: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows = [{key: item[key] for key in ("document", "document_id", "sha256") if item.get(key) is not None}
            for item in sources]
    return list({(row.get("document_id"), row.get("sha256")): row for row in rows}.values())


def turns_of(messages: list[dict[str, Any]], before: str | None = None) -> list[Turn]:
    """Question and answer pairs with a finished answer; of several answers to one question, the last one."""
    questions, answers = {}, {}
    earlier = True
    for item in messages:
        if item["role"] == "user" and (item.get("context") or {}).get("kind"):
            continue  # a carried summary is not a question (see continuation); nor is its draft an answer to one
        if item["role"] == "user":
            earlier = earlier and item["id"] != before  # a later answer may still belong to an earlier question
            if earlier:
                questions[item["id"]] = item["content"]
        elif item["state"] in _IN_HISTORY and item["content"].strip():
            answers[item["reply_to"]] = item
    return [_turn(text, answers[key], messages) for key, text in questions.items()
            if key in answers and not is_key_like(answers[key]["content"])]


def _own_sources(context: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    # An answer about a picture can repeat what it showed, so the picture counts as a source of it.
    pictures = tuple({"document": item["name"], "sha256": item["source_sha256"]} for item in context.get("pictures") or ())
    return (*(context.get("sources") or ()), *pictures)


def _is_known(context: Mapping[str, Any]) -> bool:
    if "origins_known" in context:
        return context["origins_known"] is True
    return context.get("history_turns") == 0 and not context.get("summary_included")  # it was given nothing to inherit


def _turn(question: str, answer: Mapping[str, Any], messages: Sequence[Mapping[str, Any]]) -> Turn:
    context = answer.get("context") or {}
    known = _is_known(context)
    inherited = context.get("origins") or () if known else _once(
        [*(context.get("origins") or ()), *_sources_before(answer, messages)])
    return Turn(question, answer["content"], context.get("classification"), (*_own_sources(context), *inherited), known)


def _sources_before(answer: Mapping[str, Any], messages: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Every source of every answer that was there when this one was written, whether it was given that answer or not."""
    found: list[Mapping[str, Any]] = []
    for item in messages:
        if item["id"] == answer["id"]:
            break
        if item["role"] == "assistant":
            context = item.get("context") or {}
            found += [*_own_sources(context), *(context.get("origins") or ())]
    return found


def traceable(turns: list[Turn]) -> tuple[list[Turn], int]:
    """The turns before the first one whose origins nobody recorded, and how many are held back."""
    count = next((index for index, turn in enumerate(turns) if not turn.known), len(turns))
    return turns[:count], len(turns) - count


def sendable(turns: list[Turn], source: ContextSource, project_id: str,
             classification: DataClassification) -> tuple[list[Turn], int]:
    """The turns before the first one that may not be sent, and how many are held back."""
    allowed = iter(source.still_allowed(project_id, [item for turn in turns for item in turn.sources], classification))
    for index, turn in enumerate(turns):
        documents = [next(allowed) for _ in turn.sources]
        if not all(documents) or not _level_permits(classification, turn.level):
            return turns[:index], len(turns) - index
    return turns, 0


def _level_permits(classification: DataClassification, level: str | None) -> bool:
    try:
        return classification.permits(parse_classification(level))
    except ValueError:
        return False
