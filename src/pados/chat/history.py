# SPDX-License-Identifier: AGPL-3.0-only
"""Which earlier answers may be sent again.

An answer can repeat its sources word for word, so it is judged by them, every time a prompt is built: by the level the
answer was written under, and by what its documents are now. From the first answer that may not be sent on, nothing is
sent, because a later answer can repeat an earlier one. The reader still sees the whole conversation.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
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
    sources: Sequence[Mapping[str, Any]] = field(default=())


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
    return [_turn(text, answers[key]) for key, text in questions.items()
            if key in answers and not is_key_like(answers[key]["content"])]


def _turn(question: str, answer: Mapping[str, Any]) -> Turn:
    context = answer.get("context") or {}
    # An answer about a picture can repeat what it showed, so the picture counts as a source of it.
    pictures = tuple({"document": item["name"], "sha256": item["source_sha256"]} for item in context.get("pictures") or ())
    return Turn(question, answer["content"], context.get("classification"),
                (*(context.get("sources") or ()), *pictures))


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
