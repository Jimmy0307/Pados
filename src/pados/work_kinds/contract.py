# SPDX-License-Identifier: AGPL-3.0-only
"""What a kind of work is. Imports nothing of the control plane, so a capability pack may use it."""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

_KIND = re.compile(r"[A-Z][A-Z0-9_]{2,39}")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_FILE = re.compile(r"[a-z0-9][a-z0-9._-]{0,79}")
OUTPUT_MAX_BYTES = 8 * 1024 * 1024


class FieldKind(StrEnum):
    DOCUMENTS = "DOCUMENTS"  # exact versions of documents of the project's knowledge
    TEXT = "TEXT"
    CHOICE = "CHOICE"
    TABLE = "TABLE"  # rows of text, one value for each column
    PICTURES = "PICTURES"  # PNG or JPEG files in the folder of the project, as they are now
    NUMBER = "NUMBER"  # a plain decimal, kept as the text the person typed
    PROJECT_CHECK = "PROJECT_CHECK"  # the name of a command the owner registered for the project; the tool gets the command
    LANGUAGE_SERVER = "LANGUAGE_SERVER"  # the name of a language server the owner allowed on this computer; the tool gets its place


class Runs(StrEnum):
    LINK_CHECK = "LINK_CHECK"
    LOCAL_MODEL = "LOCAL_MODEL"
    TOOL = "TOOL"  # ``WorkKind.tool`` in its own process


class Outcome(StrEnum):
    COMPLETE = "COMPLETE"  # the whole request was met; only this can become a result candidate
    PARTIAL = "PARTIAL"
    UNRESOLVED = "UNRESOLVED"


class ToolRefused(ValueError):
    """A tool can not work with this input. ``code`` is closed and carries no content.

    ``where`` names the place in the person's own input, for example ``B7`` or a name they typed.
    """

    def __init__(self, code: str, where: str = "") -> None:
        super().__init__(code)
        self.code, self.where = code, where


@dataclass(frozen=True)
class Label:
    zh: str
    en: str


@dataclass(frozen=True)
class Choice:
    value: str
    label: Label


@dataclass(frozen=True)
class Column:
    name: str
    label: Label
    choices: tuple[Choice, ...] = ()
    required: bool = True
    maximum: int = 500  # characters


@dataclass(frozen=True)
class InputField:
    """One typed input. ``maximum`` counts documents, pictures, characters or rows, by ``kind``; it is the largest NUMBER."""

    name: str
    kind: FieldKind
    label: Label
    maximum: int
    help: Label | None = None
    required: bool = True
    formats: tuple[str, ...] = ()  # DOCUMENTS: the format labels accepted; empty accepts all
    choices: tuple[Choice, ...] = ()
    columns: tuple[Column, ...] = ()
    minimum: int = 0  # the smallest NUMBER
    # DOCUMENTS: the formats of which the tool gets ``Passage.source``. Such a document that was imported before that was
    # kept is refused when a person asks.
    exact: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        shaped = {FieldKind.CHOICE: bool(self.choices), FieldKind.TABLE: bool(self.columns)}.get(self.kind, True)
        if not _NAME.fullmatch(self.name) or self.maximum < 1 or self.minimum > self.maximum or not shaped:
            raise ValueError("WORK_KIND_FIELD_INVALID")


@dataclass(frozen=True)
class OutputFile:
    name: str
    media_type: str
    label: Label
    always: bool = True

    def __post_init__(self) -> None:
        if not _FILE.fullmatch(self.name) or ".." in self.name:
            raise ValueError("WORK_KIND_OUTPUT_INVALID")


@dataclass(frozen=True)
class Passage:
    number: int
    anchor: Mapping[str, Any]
    section: str | None
    text: str  # made for people and search: white space is collapsed, and a cell can not be told from the next
    source: Any = None  # with ``InputField.exact``: the cells (``pados.work_kinds.cells``) or the lines as they are in the file


def drawing_label(anchor: Mapping[str, Any]) -> str:
    """Where a passage of a drawing is, for people: ``model space, layer NOTES, handles 2F to 3A``."""
    if anchor["part"] != "texts":
        return f"names of {anchor['part']}"
    place = {"MODEL": "model space", "PAPER": "paper space"}.get(anchor["place"], str(anchor["place"]).replace("BLOCK ", "block ", 1))
    first, last = anchor.get("first"), anchor.get("last")
    handles = "" if not first else f", handle {first}" if first == last else f", handles {first} to {last}"
    return f"{place}, layer {anchor['layer']}{handles}"


@dataclass(frozen=True)
class Document:
    """One exact version of a project document, as it was imported. ``sha256`` is the digest of the original file."""

    document_id: str
    version: int
    title: str
    file_name: str
    format: str
    sha256: str
    passages: tuple[Passage, ...]
    warnings: tuple[str, ...] = ()  # what the import said it did not read, as closed codes


@dataclass(frozen=True)
class ToolInput:
    title: str
    text: str
    values: Mapping[str, Any]  # TEXT, CHOICE and NUMBER: str; TABLE: a list of {column: str}; PROJECT_CHECK and LANGUAGE_SERVER: what the owner allowed
    documents: Mapping[str, tuple[Document, ...]]


@dataclass(frozen=True)
class ToolResult:
    outcome: Outcome
    files: Mapping[str, bytes]  # by ``OutputFile.name``
    evidence: Mapping[str, Any] = field(default_factory=dict)  # small facts for the person: counts, codes, warnings


@dataclass(frozen=True)
class WorkKind:
    kind_id: str
    version: str
    label: Label
    help: Label
    runs: Runs
    inputs: tuple[InputField, ...] = ()
    outputs: tuple[OutputFile, ...] = ()
    tool: Callable[[ToolInput], ToolResult] | None = None
    timeout_seconds: int = 120
    # Looks at the cleaned values before anything is stored and raises ToolRefused, so a person learns of a mistake in
    # what they typed before they approve. Documents are references here; their content is only read by the tool.
    check: Callable[[Mapping[str, Any]], None] | None = None
    # What must still be the same at the step although nobody typed it, such as the last commit: asked with the project folder
    # when the approval is made. Raises ToolRefused.
    fixes: Callable[[Path], Mapping[str, str]] | None = None

    def __post_init__(self) -> None:
        names = [item.name for item in self.inputs], [item.name for item in self.outputs]
        if (not _KIND.fullmatch(self.kind_id) or any(len(set(group)) != len(group) for group in names)
                or (self.runs is Runs.TOOL) != (self.tool is not None)
                or (self.check is not None and self.runs is not Runs.TOOL)
                or (self.runs is Runs.TOOL and not self.outputs) or not 1 <= self.timeout_seconds <= 600):
            raise ValueError("WORK_KIND_INVALID")
