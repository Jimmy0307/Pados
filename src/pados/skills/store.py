# SPDX-License-Identifier: AGPL-3.0-only
"""The skills of this installation (``skills.json`` and one copy per text in ``skills/<sha256>.md``).

PADOS works with its own copy, so an edit of the original file changes nothing until a person adds it again. The copy is
hashed at each use. An enablement names a project and a digest; a new text has to be enabled again.
"""
from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field

from pados.extensions.store import ExtensionError, OwnerFile, Record
from pados.identity.fs_security import create_private_file, make_private_directory
from pados.skills.document import MAX_SKILL_BYTES, SkillFacts, parse_skill


class Enablement(Record):
    project_id: str
    sha256: str
    enabled_at: datetime


class SkillEntry(Record):
    facts: SkillFacts
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    origin: str = Field(max_length=1000)
    added_at: datetime
    enabled: tuple[Enablement, ...] = Field(default=(), max_length=64)
    versions: dict[str, str] = Field(default_factory=dict)  # every version seen so far, with its digest

    def state(self, project_id: str) -> str:
        found = next((item for item in self.enabled if item.project_id == project_id), None)
        if found is None:
            return "NOT_ENABLED"
        return "ENABLED" if found.sha256 == self.sha256 else "CHANGED"


class Skills(Record):
    schema_version: Literal["pados.skills.v1"] = "pados.skills.v1"
    skills: tuple[SkillEntry, ...] = Field(default=(), max_length=100)


def _read(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            return handle.read(MAX_SKILL_BYTES + 1)
    except OSError:
        raise ExtensionError("SKILL_FILE_UNREADABLE") from None


class SkillStore:
    def __init__(self, directory: Path) -> None:
        self._texts = Path(directory) / "skills"
        self._file = OwnerFile(Path(directory) / "skills.json", Skills, invalid="SKILLS_INVALID")

    def list(self) -> tuple[SkillEntry, ...]:
        return self._file.load().skills

    def get(self, name: str) -> SkillEntry:
        found = next((item for item in self.list() if item.facts.name == name), None)
        if found is None:
            raise ExtensionError("SKILL_NOT_FOUND")
        return found

    def add(self, source: Path) -> SkillEntry:
        """Copy a skill file into PADOS. It is enabled nowhere by this."""
        raw = _read(source)
        facts, _ = parse_skill(raw)
        digest = hashlib.sha256(raw).hexdigest()
        make_private_directory(self._texts.parent)
        make_private_directory(self._texts)
        target = self._texts / f"{digest}.md"
        if not target.exists():
            with os.fdopen(create_private_file(target), "wb") as handle:
                handle.write(raw)
        result: list[SkillEntry] = []

        def edit(current: Skills) -> Skills:
            old = next((item for item in current.skills if item.facts.name == facts.name), None)
            versions = dict(old.versions) if old else {}
            if versions.get(facts.version, digest) != digest:
                raise ExtensionError("SKILL_VERSION_HAS_ANOTHER_TEXT")  # a version names one text for good
            entry = SkillEntry(facts=facts, sha256=digest, origin=str(source.absolute()), added_at=datetime.now(UTC),
                               enabled=old.enabled if old else (), versions={**versions, facts.version: digest})
            result.append(entry)
            return Skills(skills=(*(item for item in current.skills if item is not old), entry))

        self._file.change(edit)
        return result[0]

    def text(self, entry: SkillEntry) -> str:
        """The complete stored file, checked against its digest."""
        raw = _read(self._texts / f"{entry.sha256}.md")
        if hashlib.sha256(raw).hexdigest() != entry.sha256:
            raise ExtensionError("SKILL_TEXT_CHANGED")
        return raw.decode("utf-8-sig").replace("\r\n", "\n")

    def original_changed(self, entry: SkillEntry) -> bool | None:
        """Whether the file it came from now has another text; None when that file is gone."""
        try:
            return hashlib.sha256(_read(Path(entry.origin))).hexdigest() != entry.sha256
        except ExtensionError:
            return None

    def _change(self, name: str, enabled: tuple[Enablement, ...] | None, digest: str | None = None) -> None:
        def edit(current: Skills) -> Skills:
            found = next((item for item in current.skills if item.facts.name == name), None)
            if found is None:
                raise ExtensionError("SKILL_NOT_FOUND")
            if digest is not None and found.sha256 != digest:
                raise ExtensionError("SKILL_CHANGED")
            rest = tuple(item for item in current.skills if item is not found)
            return Skills(skills=rest if enabled is None else (*rest, found.model_copy(update={"enabled": enabled})))

        self._file.change(edit)

    def enable(self, name: str, digest: str, project_id: str) -> None:
        """Enable exactly the text with this digest; the caller showed it to a person."""
        project_id = _project(project_id)
        entry = self.get(name)
        self.text(entry)
        kept = tuple(item for item in entry.enabled if item.project_id != project_id)
        self._change(name, (*kept, Enablement(project_id=project_id, sha256=digest, enabled_at=datetime.now(UTC))), digest)

    def disable(self, name: str, project_id: str) -> None:
        project_id = _project(project_id)
        self._change(name, tuple(item for item in self.get(name).enabled if item.project_id != project_id))

    def remove(self, name: str) -> None:
        self._change(name, None)

    def text_for(self, name: str, digest: str, project_id: str) -> str:
        """The instructions for a model step whose approved plan names this skill, digest and project."""
        entry = self.get(name)
        if entry.sha256 != digest:
            raise ExtensionError("SKILL_CHANGED")
        if (state := entry.state(_project(project_id))) != "ENABLED":
            raise ExtensionError(f"SKILL_{state}")
        _, body = parse_skill(self.text(entry).encode("utf-8"))
        return body


def _project(project_id: str) -> str:
    try:
        return str(UUID(project_id))
    except ValueError:
        raise ExtensionError("SKILL_PROJECT_INVALID") from None
