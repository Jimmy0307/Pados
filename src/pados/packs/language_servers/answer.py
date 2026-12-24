# SPDX-License-Identifier: AGPL-3.0-only
"""What a language server answered, checked outside the sandbox. Everything in it is untrusted.

A place counts only when it names a file that PADOS itself copied, by its exact name; the disk is never asked. Every other
place is "outside of the project" and is not opened.
"""
from __future__ import annotations

import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pados.dev_factory.shown import escaped, without_places
from pados.packs.language_servers.copy_check import read_plain
from pados.packs.language_servers.project import Project
from pados.packs.language_servers.protocol import index_of

ANSWER_FILE_MAX = 24 * 1024 * 1024
TOO_MANY = "TOO_MANY_PROGRAMS"  # the detail ``inside.py`` writes when the system refused the server another program or thread
_URI = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):(.*)", re.DOTALL)
_ENCODED, _PERCENT = re.compile(rb"(?:[^%]|%[0-9A-Fa-f]{2})*"), re.compile(rb"%([0-9A-Fa-f]{2})")
_DRIVE = re.compile(r"/[A-Za-z](:|%3[Aa])/")
Count = Annotated[int, Field(ge=0, lt=2**31)]
Where = tuple[str, Count, Count, Count, Count]
Problem = tuple[Count, Count, Count, Count, Annotated[int, Field(ge=1, le=4)], str, str]


class AnswerInvalid(ValueError):
    """The file the sandbox left is no answer."""


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    state: Literal["DONE", "DIED", "TIMEOUT", "PROTOCOL", "NOT_SUPPORTED"]
    detail: Annotated[str, Field(max_length=80, pattern=r"^[A-Za-z_]*$")]
    encoding: Literal["utf-8", "utf-16", "utf-32"]
    definition: list[Where]
    references: list[Where]
    problems: dict[str, list[Problem]]
    failed: list[Literal["definition", "references"]]
    unsettled: list[str]
    unconfirmed: Count  # files that were not asked a second time
    unusable: Count
    full: bool
    asked_to_edit: Count
    errors: Annotated[str, Field(max_length=8000)]


def read_answer(path: Path) -> Answer:
    """Read after every process of the sandbox has ended, so nothing can change it any more."""
    try:
        return Answer.model_validate_json(read_plain(path.parent, path.name, ANSWER_FILE_MAX))
    except (OSError, ValidationError, RecursionError):
        raise AnswerInvalid("ANSWER_INVALID") from None


@dataclass(frozen=True, order=True)
class Place:
    """Lines and columns count from 1; a column counts characters. ``end_column`` is the first one after the place."""

    path: str
    line: int
    column: int
    end_line: int
    end_column: int


@dataclass(frozen=True, order=True)
class Outside:
    """Somewhere else: in the server's own library, or in a place PADOS does not name. ``line`` counts from 1."""

    name: str
    line: int


def _parts(uri: str) -> tuple[str, ...] | None:
    """The folders and the file of a ``file`` URI of this computer, or None."""
    found = _URI.fullmatch(uri)
    if found is None or found[1].lower() != "file" or not found[2].startswith("///") or "?" in uri or "#" in uri:
        return None  # another scheme, or another computer
    try:
        encoded = found[2][2:].encode("utf-8")
        if not _ENCODED.fullmatch(encoded):
            return None
        path = _PERCENT.sub(lambda hit: bytes.fromhex(hit[1].decode("ascii")), encoded).decode("utf-8")
    except UnicodeError:
        return None
    if sys.platform == "win32":
        if not _DRIVE.match(found[2][2:]):
            return None
        path = path[1:].replace("\\", "/")
    parts = tuple(path.split("/"))
    unusable = any(not part or part in (".", "..") or "\0" in part or (sys.platform == "win32" and ":" in part) for part in parts[1:])
    return None if unusable else parts


def _same(part: str) -> str:
    return part.lower() if sys.platform == "win32" else part


def _below(parts: tuple[str, ...], folder: str) -> tuple[str, ...] | None:
    pure = PureWindowsPath(folder) if sys.platform == "win32" else PurePosixPath(folder)
    root = tuple(pure.as_posix().split("/"))
    if len(parts) <= len(root) or [_same(item) for item in parts[:len(root)]] != [_same(item) for item in root]:
        return None
    return parts[len(root):]


class Reader:
    """Turns places of the server into places of the project. ``copy`` and ``library`` are folders as the server saw them."""

    def __init__(self, project: Project, encoding: str, copy: str, library: str) -> None:
        self.project, self.encoding, self.copy, self.library = project, encoding, copy, library
        self._names: dict[str, str | None] = {}
        for path in project.files:  # a spelling that could mean two files means none
            self._names[_same(path)] = None if _same(path) in self._names else path

    def path_of(self, uri: str) -> str | None:
        parts = _parts(uri)
        below = None if parts is None else _below(parts, self.copy)
        name = "" if below is None else "/".join(below)
        return name if name in self.project.files else self._names.get(_same(name))

    def _outside(self, uri: str) -> str:
        parts = _parts(uri)
        below = None if parts is None else _below(parts, self.library)
        if below is not None:
            return clean("/".join(below[1:] or below), 200)
        return clean(uri.partition(":///")[2], 200) if uri.startswith("bundled:///") else ""

    def range_of(self, path: str, numbers: tuple[int, int, int, int]) -> Place | None:
        """None when the lines are not in the file. A character past the end of its line means the end of the line."""
        line, start, end_line, end = numbers
        lines = self.project.files[path].lines
        if not line <= end_line < len(lines):
            return None
        column, end_column = (index_of(lines[row], count, self.encoding) + 1 for row, count in ((line, start), (end_line, end)))
        return Place(path, line + 1, column, end_line + 1, end_column) if (line, column) <= (end_line, end_column) else None

    def places(self, found: list[Where]) -> tuple[list[Place], dict[tuple[str, int, int], Outside], int]:
        """Places in the project, places outside by what the server called them, and how many can not be right."""
        within: set[Place] = set()
        outside: dict[tuple[str, int, int], Outside] = {}
        bad = 0
        for uri, *numbers in found:
            path = self.path_of(uri)
            if path is None:
                outside[uri, numbers[0], numbers[1]] = Outside(self._outside(uri), numbers[0] + 1)
            elif (place := self.range_of(path, (numbers[0], numbers[1], numbers[2], numbers[3]))) is not None:
                within.add(place)
            else:
                bad += 1
        return sorted(within), outside, bad


def clean(text: str, limit: int, places: Mapping[Path, str] = MappingProxyType({})) -> str:
    """Text of the server for a person: folders of this computer named by a word, invisible and turning characters written out."""
    hidden = without_places(text, {PurePath(place): word for place, word in places.items()})
    shown = escaped(hidden)
    return shown if len(shown) <= limit else f"{shown[:limit]}…"


