# SPDX-License-Identifier: AGPL-3.0-only
"""How pictures travel in a call: always with the last question of the person, in the form each runtime family reads."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pados.pictures.contract import MAX_PICTURES, Picture, PictureRefused, prepare


def checked(value: object) -> tuple[Picture, ...]:
    """The pictures of a call, looked at once more right before they leave. ``PictureRefused`` for anything that
    ``prepare`` did not make: this is where a picture with metadata would be stopped."""
    if value is None:
        return ()
    found = tuple(value) if isinstance(value, list | tuple) else ()
    if not found and value not in ((), []):
        raise PictureRefused("PICTURE_INVALID")
    if len(found) > MAX_PICTURES:
        raise PictureRefused("PICTURE_TOO_MANY")
    for item in found:
        if not isinstance(item, Picture) or prepare(item.data) != item:
            raise PictureRefused("PICTURE_INVALID")
    return found


def _with_last_question(messages: Sequence[Mapping[str, Any]], change: Mapping[str, Any]) -> list[dict[str, Any]]:
    last = max((index for index, item in enumerate(messages) if item["role"] == "user"), default=None)
    if last is None:
        raise PictureRefused("PICTURE_WITHOUT_QUESTION")
    return [{**item, **change} if index == last else dict(item) for index, item in enumerate(messages)]


def _question(messages: Sequence[Mapping[str, Any]]) -> str:
    return next((str(item["content"]) for item in reversed(messages) if item["role"] == "user"), "")


def ollama_messages(messages: Sequence[Mapping[str, Any]], pictures: Sequence[Picture]) -> list[dict[str, Any]]:
    if not pictures:
        return [dict(item) for item in messages]
    return _with_last_question(messages, {"images": [item.base64 for item in pictures]})


def openai_messages(messages: Sequence[Mapping[str, Any]], pictures: Sequence[Picture]) -> list[dict[str, Any]]:
    """Content parts with ``data:`` addresses. A runtime is never given an address that it would have to fetch."""
    if not pictures:
        return [dict(item) for item in messages]
    parts = [{"type": "text", "text": _question(messages)},
             *({"type": "image_url", "image_url": {"url": item.data_uri}} for item in pictures)]
    return _with_last_question(messages, {"content": parts})
