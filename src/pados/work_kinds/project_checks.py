# SPDX-License-Identifier: AGPL-3.0-only
"""The commands an owner registered for a project, such as its own tests.

Only ``pados project check add`` writes this file, for a person at the terminal. A work request names a check of its
project; the exact arguments are then bound into the request, shown for approval and compared with this file again at the
step. This module runs nothing: ``pados.dev_factory.project_checks`` does, inside the sandbox of the development factory.
"""
from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from pados.connectivity.storage import atomic_write_json, store_lock
from pados.execution.context import canonical_hash
from pados.memory.security import contains_secret
from pados.work_kinds.contract import FieldKind

SCHEMA: Final = "pados.project-checks.v1"
MAX_BYTES, CHECKS_MAX = 256 * 1024, 20
TIMEOUT_MAX = 420  # seconds: the step itself may take 600, and the sandbox is made and tested first
PYTHON = "{python}"
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")


class CheckError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ProjectCheck(_Model):
    """One command. ``{python}`` stands for ``python``; every other argument is passed exactly as written, by no shell."""

    name: str
    argv: tuple[str, ...] = Field(min_length=1, max_length=40)
    python: str = Field(min_length=1, max_length=1000)  # a full path; it stays on this computer
    timeout_seconds: int = Field(default=300, ge=1, le=TIMEOUT_MAX)

    @field_validator("name")
    @classmethod
    def plain_name(cls, value: str) -> str:
        if not _NAME.fullmatch(value):
            raise ValueError("PROJECT_CHECK_NAME_INVALID")
        return value

    @field_validator("argv")
    @classmethod
    def plain_arguments(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not part or len(part) > 500 or not part.isprintable() for part in value):
            raise ValueError("PROJECT_CHECK_ARGUMENT_INVALID")
        if contains_secret(" ".join(value)):
            raise ValueError("WORK_TEXT_LOOKS_LIKE_A_KEY")
        return value

    @field_validator("python")
    @classmethod
    def full_path(cls, value: str) -> str:
        if not Path(value).is_absolute():
            raise ValueError("PROJECT_CHECK_PYTHON_NOT_ABSOLUTE")
        return value

    @property
    def digest(self) -> str:
        return canonical_hash(self.model_dump(mode="json"))

    def bound(self) -> dict[str, Any]:
        """What a request freezes. The place of the interpreter is private, so only the digest covers it."""
        return {"name": self.name, "argv": list(self.argv), "timeout_seconds": self.timeout_seconds, "sha256": self.digest}


class ProjectChecks(_Model):
    schema_version: Literal["pados.project-checks.v1"] = Field(default=SCHEMA, alias="schema")
    projects: dict[UUID, tuple[ProjectCheck, ...]] = {}


def check_of(**fields: Any) -> ProjectCheck:
    try:
        return ProjectCheck(**fields)
    except ValidationError as exc:
        first = exc.errors()[0]
        reason = first.get("ctx", {}).get("error")
        raise CheckError(str(reason) if reason else "PROJECT_CHECK_ARGUMENT_INVALID", str(first["loc"][0])) from None


class ProjectCheckStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _load(self) -> ProjectChecks:
        try:
            facts = os.lstat(self.path)
        except FileNotFoundError:
            return ProjectChecks()
        try:
            if not stat.S_ISREG(facts.st_mode) or facts.st_size > MAX_BYTES:
                raise ValueError("PROJECT_CHECKS_FILE_INVALID")
            return ProjectChecks.model_validate(json.loads(self.path.read_bytes()))
        except (OSError, ValueError):
            raise CheckError("PROJECT_CHECKS_FILE_INVALID") from None

    def of_project(self, project_id: str) -> tuple[ProjectCheck, ...]:
        return self._load().projects.get(UUID(project_id), ())

    def get(self, project_id: str, name: str) -> ProjectCheck:
        found = next((item for item in self.of_project(project_id) if item.name == name), None)
        if found is None:
            raise CheckError("PROJECT_CHECK_NOT_REGISTERED", name)
        return found

    def put(self, project_id: str, check: ProjectCheck) -> None:
        def _with(found: tuple[ProjectCheck, ...]) -> tuple[ProjectCheck, ...]:
            kept = tuple(item for item in found if item.name != check.name)
            if len(kept) >= CHECKS_MAX:
                raise CheckError("PROJECT_CHECKS_TOO_MANY", str(CHECKS_MAX))
            return (*kept, check)

        self._change(project_id, _with)

    def remove(self, project_id: str, name: str) -> None:
        self.get(project_id, name)
        self._change(project_id, lambda found: tuple(item for item in found if item.name != name))

    def _change(self, project_id: str, change: Callable[[tuple[ProjectCheck, ...]], tuple[ProjectCheck, ...]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with store_lock(self.path):
            current, project = self._load(), UUID(project_id)
            projects = {**current.projects, project: change(current.projects.get(project, ()))}
            made = ProjectChecks(projects={key: value for key, value in projects.items() if value})
            atomic_write_json(self.path, made.model_dump(mode="json", by_alias=True))


class OwnerAllows(Protocol):
    """What the owner allowed by name at the terminal: what a request freezes of it, and what the step gets."""

    def bound(self, project_id: str, name: str) -> dict[str, Any]: ...
    def for_step(self, project_id: str, bound: dict[str, Any]) -> dict[str, Any]: ...


class RegisteredChecks:
    """What binding and the step need of one installation: the registered commands and a private folder to work in."""

    def __init__(self, path: str | Path, area: Path, servers: OwnerAllows | None = None) -> None:
        self.store, self.area, self.servers = ProjectCheckStore(path), area, servers

    def of_kind(self, kind: FieldKind) -> OwnerAllows:
        """Who answers for a field of this kind."""
        if kind is not FieldKind.LANGUAGE_SERVER:
            return self
        if self.servers is None:
            raise CheckError("LANGUAGE_SERVER_NOT_ALLOWED")
        return self.servers

    def bound(self, project_id: str, name: str) -> dict[str, Any]:
        return self.store.get(project_id, name).bound()

    def for_step(self, project_id: str, bound: dict[str, Any]) -> dict[str, Any]:
        """The command as approved, with what only this computer needs; refused when the owner changed it since.
        The commit is compared where the files are taken (``run_check``)."""
        try:
            found = self.store.get(project_id, str(bound["name"]))
        except CheckError as exc:
            raise CheckError("PROJECT_CHECK_CHANGED", exc.detail) from None
        if found.bound() != {key: value for key, value in bound.items() if key != "commit"} or not bound.get("commit"):
            raise CheckError("PROJECT_CHECK_CHANGED", found.name)
        return {**bound, "python": found.python, "area": str(self.area / UUID(project_id).hex)}


def registered_checks(settings: Any) -> RegisteredChecks:
    from pados.install.home import resolve_home
    from pados.work_kinds.language_servers import language_servers

    return RegisteredChecks(settings.project_checks_path, resolve_home() / "project-checks", language_servers(settings))
