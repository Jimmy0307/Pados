# SPDX-License-Identifier: AGPL-3.0-only
"""The approved plan: everything a run may do, bound by one digest."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from pados.enterprise.classification import DataClassification
from pados.worker.schemas import RISK_ORDER, RiskLevel

PLAN_SCHEMA = "pados.dev-factory.plan.v1"
MAX_PLAN_BYTES = 256 * 1024
Agent = Literal["CODEX", "CLAUDE_CODE"]
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


class FactoryError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Check(_Model):
    """One command that must exit 0. ``{python}`` stands for the interpreter named in the plan."""

    name: str = Field(min_length=1, max_length=60)
    argv: tuple[str, ...] = Field(min_length=1, max_length=40)
    timeout_seconds: int = Field(default=600, ge=1, le=3600)


class Task(_Model):
    task_id: str
    objective: str = Field(min_length=1, max_length=8000)
    depends_on: tuple[str, ...] = ()
    paths: tuple[str, ...] = Field(min_length=1, max_length=50)  # files, or directories ending in "/"
    checks: tuple[str, ...] = Field(min_length=1)
    risk: RiskLevel = RiskLevel.MEDIUM
    worker: Agent = "CODEX"

    @field_validator("task_id")
    @classmethod
    def identifier(cls, value: str) -> str:
        if not _ID.fullmatch(value):
            raise ValueError("TASK_ID_INVALID")
        return value

    @field_validator("paths")
    @classmethod
    def inside_the_repository(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for item in value:
            path = PurePosixPath(item)
            if (path.is_absolute() or ".." in path.parts or not path.parts or "\\" in item or ":" in item
                    or any(part.lower() == ".git" for part in path.parts)):
                raise ValueError("TASK_PATH_INVALID")
        return value


class SkillChoice(_Model):
    """Instructions a person enabled for a project (``pados skill``), by their exact text."""

    name: str = Field(min_length=1, max_length=64)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    project_id: str = Field(min_length=36, max_length=36)


class Plan(_Model):
    schema_version: Literal["pados.dev-factory.plan.v1"] = Field(alias="schema")
    goal: str = Field(min_length=1, max_length=8000)
    repository: str
    base: str = Field(pattern=r"^[0-9a-f]{40}$")  # an exact commit, not a name that can move
    classification: DataClassification  # of the whole repository: an agent may ask for any file
    python: str = Field(min_length=1)  # the interpreter the checks run with; the sandbox test needs one too
    checks: tuple[Check, ...] = Field(min_length=1, max_length=20)
    tasks: tuple[Task, ...] = Field(min_length=1, max_length=50)
    max_repairs: int = Field(default=2, ge=0, le=5)
    agent_timeout_seconds: int = Field(default=1200, ge=30, le=7200)
    max_agent_calls: int = Field(default=60, ge=1, le=500)
    check_memory_mib: int = Field(default=4096, ge=256, le=65536)  # for a check's whole process tree
    skills: tuple[SkillChoice, ...] = Field(default=(), max_length=5)

    @field_validator("repository")
    @classmethod
    def absolute(cls, value: str) -> str:
        if not os.path.isabs(value):
            raise ValueError("REPOSITORY_PATH_NOT_ABSOLUTE")
        return value

    @model_validator(mode="after")
    def consistent(self) -> Plan:
        ids, names = [task.task_id for task in self.tasks], [check.name for check in self.checks]
        if len(set(ids)) != len(ids) or len(set(names)) != len(names):
            raise ValueError("PLAN_NAME_DUPLICATE")
        if any(name not in names for task in self.tasks for name in task.checks):
            raise ValueError("PLAN_CHECK_UNKNOWN")
        done: set[str] = set()
        while len(done) < len(ids):
            ready = {task.task_id for task in self.tasks if task.task_id not in done and set(task.depends_on) <= done}
            if not ready:
                raise ValueError("PLAN_DEPENDENCY_INVALID")
            done |= ready
        return self

    @property
    def digest(self) -> str:
        # A plan without skills keeps the digest it had before plans could name skills.
        fields = self.model_dump(mode="json", by_alias=True, exclude=None if self.skills else {"skills"})
        document = json.dumps(fields, sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(document.encode("utf-8")).hexdigest()

    def argv(self, name: str, *, python: str | None = None) -> tuple[list[str], int]:
        check = next(item for item in self.checks if item.name == name)
        return [python or self.python if part == "{python}" else part for part in check.argv], check.timeout_seconds


def high_risk(task: Task) -> bool:
    return RISK_ORDER[task.risk] >= RISK_ORDER[RiskLevel.HIGH]


def reviewer_of(task: Task) -> Agent:
    """Always the other provider: a worker never reviews its own result."""
    return "CLAUDE_CODE" if task.worker == "CODEX" else "CODEX"


_CODES = ("TASK_ID_INVALID", "TASK_PATH_INVALID", "REPOSITORY_PATH_NOT_ABSOLUTE", "PLAN_NAME_DUPLICATE",
          "PLAN_CHECK_UNKNOWN", "PLAN_DEPENDENCY_INVALID")


def parse_plan(document: Any) -> Plan:
    try:
        return Plan.model_validate(document)
    except ValidationError as exc:
        text = str(exc)
        raise FactoryError(next((code for code in _CODES if code in text), "PLAN_INVALID")) from None


def load_plan(path: Path) -> Plan:
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_PLAN_BYTES:
            raise FactoryError("PLAN_INVALID")
        return parse_plan(json.loads(raw.decode("utf-8-sig")))
    except OSError:
        raise FactoryError("PLAN_UNAVAILABLE") from None
    except ValueError:
        raise FactoryError("PLAN_INVALID") from None
