# SPDX-License-Identifier: AGPL-3.0-only
"""The file format of a skill: a few typed lines between ``---`` and then Markdown.

    ---
    name: careful-review
    version: 1.0.0
    purpose: Review a change for data loss first
    inputs: the change, the task
    requires: (capability ids, or nothing)
    licence: MIT
    source: https://example.org/skills/careful-review
    ---
    Read the whole change before ...

This is not YAML: one line is one field, and a list is separated by commas. What is not understood is refused.
"""
from __future__ import annotations

import re

from pydantic import Field, ValidationError, field_validator

from pados.enterprise.secrets import looks_like_secret
from pados.extensions.store import ExtensionError, Record, closed_code
from pados.extensions.text import visible

MAX_SKILL_BYTES = 32 * 1024
_FIELDS = frozenset({"name", "version", "purpose", "inputs", "requires", "licence", "source"})
_LISTS = frozenset({"inputs", "requires"})
_VERSION = re.compile(r"^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_CAPABILITY = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_LICENCE = re.compile(r"^[A-Za-z0-9.+ ()-]{1,80}$")


class SkillFacts(Record):
    name: str
    version: str
    purpose: str = Field(min_length=1, max_length=300)
    inputs: tuple[str, ...] = Field(default=(), max_length=20)
    requires: tuple[str, ...] = Field(default=(), max_length=20)  # what the work needs; having it is decided elsewhere
    licence: str
    source: str = Field(min_length=1, max_length=300)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not _NAME.fullmatch(value):
            raise ValueError("SKILL_NAME_INVALID")
        return value

    @field_validator("version")
    @classmethod
    def _version(cls, value: str) -> str:
        if not _VERSION.fullmatch(value):
            raise ValueError("SKILL_VERSION_INVALID")
        return value

    @field_validator("requires")
    @classmethod
    def _requires(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not _CAPABILITY.fullmatch(item) for item in value):
            raise ValueError("SKILL_CAPABILITY_INVALID")
        return value

    @field_validator("licence")
    @classmethod
    def _licence(cls, value: str) -> str:
        if not _LICENCE.fullmatch(value):
            raise ValueError("SKILL_LICENCE_INVALID")
        return value


def _hidden(text: str) -> bool:
    """Characters a reviewer cannot see: controls, direction marks, zero-width letters and tag characters."""
    return any(not visible(ch) and ch not in "\n\t" for ch in text)


def parse_skill(raw: bytes) -> tuple[SkillFacts, str]:
    """Facts and instructions. Refuses text whose review would not show what a model reads."""
    if len(raw) > MAX_SKILL_BYTES:
        raise ExtensionError("SKILL_TOO_LARGE")
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise ExtensionError("SKILL_NOT_UTF8") from None
    if _hidden(text):
        raise ExtensionError("SKILL_HAS_HIDDEN_CHARACTERS")
    if looks_like_secret(text):
        raise ExtensionError("SKILL_CONTAINS_KEY_VALUE")
    head, found, body = text.removeprefix("---\n").partition("\n---\n")
    if not text.startswith("---\n") or not found or not body.strip():
        raise ExtensionError("SKILL_FORMAT_INVALID")
    fields: dict[str, object] = {}
    for line in head.split("\n"):
        key, colon, value = line.partition(":")
        if not colon or key not in _FIELDS or key in fields:
            raise ExtensionError("SKILL_FORMAT_INVALID")
        fields[key] = tuple(part.strip() for part in value.split(",") if part.strip()) if key in _LISTS else value.strip()
    try:
        return SkillFacts.model_validate(fields), body.strip() + "\n"
    except ValidationError as exc:
        raise ExtensionError(closed_code(exc, "SKILL_FORMAT_INVALID")) from None
