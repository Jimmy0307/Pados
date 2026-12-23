# SPDX-License-Identifier: AGPL-3.0-only
"""Plan drafts for the factory page: written by a person, or first proposed by the admitted local model.

The page names a registered project and never a path. Repository, commit, classification and interpreter are read here.
"""
from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from pados.dev_factory.draft import draft_plan
from pados.dev_factory.draft_store import ASKED, STARTED, Draft, DraftStore, drafts_beside
from pados.dev_factory.plan import PLAN_SCHEMA, Check, FactoryError, Plan, reviewer_of
from pados.dev_factory.runner import egress_allowed
from pados.dev_factory.tree import Repository
from pados.enterprise.classification import DataClassification
from pados.local_question.service import UNUSABLE, QuestionFailed, ask
from pados.runtime_plane.tokens import estimate_tokens
from pados.work_management.common import WorkRefused, clean_text, rows
from pados.work_management.factory_view import _shown
from pados.work_management.links import level_of

PURPOSE = "FACTORY_PLAN_DRAFT"
DEFAULT_CHECK = ("{python}", "-m", "pytest", "-q")
_STATUS = {"DRAFT_NOT_FOUND": 404, "DRAFT_CHANGED_SINCE_READ": 409, "DRAFT_ALREADY_STARTED": 409, "DRAFT_LIMIT_REACHED": 409}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CheckText(_Body):
    name: str = Field(min_length=1, max_length=60)
    argv: list[str] = Field(min_length=1, max_length=40)
    timeout_seconds: int = Field(default=600, ge=1, le=3600)


class TaskText(_Body):
    task_id: str = Field(max_length=40)
    objective: str = Field(min_length=1, max_length=8000)
    depends_on: list[str] = Field(default_factory=list, max_length=50)
    paths: list[str] = Field(min_length=1, max_length=50)
    checks: list[str] = Field(min_length=1, max_length=20)
    risk: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"
    worker: Literal["CODEX", "CLAUDE_CODE"] = "CODEX"


class DraftAsk(_Body):
    """``use_model`` False: the page starts with one empty task for the person to describe."""

    goal: str = Field(min_length=1, max_length=8000)
    checks: list[CheckText] = Field(default_factory=list, max_length=20)
    use_model: bool = True


class DraftRevision(_Body):
    revision: int = Field(ge=1)


class DraftEdit(DraftRevision):
    goal: str = Field(min_length=1, max_length=8000)
    tasks: list[TaskText] = Field(min_length=1, max_length=50)
    checks: list[CheckText] = Field(min_length=1, max_length=20)
    max_repairs: int = Field(ge=0, le=5)
    max_agent_calls: int = Field(ge=1, le=500)


@dataclass(frozen=True)
class _Source:
    """What the server knows about the project's repository."""

    root: Path
    base: str
    files: tuple[str, ...]
    level: DataClassification


def refused(exc: FactoryError) -> WorkRefused:
    return WorkRefused(exc.code, _STATUS.get(exc.code, 422 if exc.code.startswith(("PLAN_", "TASK_")) else 409))


def _source(session: Session, project_id: str) -> _Source:
    found = rows(session, "SELECT root_path, classification, status FROM projects WHERE id = CAST(:id AS uuid)", {"id": project_id})
    if not found:
        raise WorkRefused("PROJECT_NOT_FOUND", 404)
    if found[0]["status"] == "archived":
        raise WorkRefused("PROJECT_IS_ARCHIVED")
    root = Path(str(found[0]["root_path"]))
    if not root.is_absolute() or not root.is_dir():
        raise WorkRefused("PROJECT_ROOT_UNAVAILABLE")
    try:
        with tempfile.TemporaryDirectory(prefix="pados-factory-") as records:
            repository = Repository.open(root, "draft", Path(records))
            base = repository.commit_of("HEAD", root)
            files = tuple(item.path for item in repository.entries(repository.tree_of(base)))
    except FactoryError as exc:
        code = "PROJECT_HAS_NO_GIT_COMMIT" if exc.code.startswith("GIT_") and exc.code != "GIT_UNAVAILABLE" else exc.code
        raise WorkRefused(code) from None
    return _Source(root, base, files, level_of(found[0]["classification"]))


def refuse_raised_level(session: Session, plan: Plan) -> None:
    """The plan holds the level its project had when it was written. A level that was raised since then counts."""
    here = os.path.normcase(plan.repository)
    for row in rows(session, "SELECT root_path, classification FROM projects", {}):
        if os.path.normcase(str(Path(str(row["root_path"])))) == here and not plan.classification.permits(level_of(row["classification"])):
            raise WorkRefused("PROJECT_LEVEL_RAISED")


def draft_view(draft: Draft | str, settings: Any) -> dict[str, Any]:
    if isinstance(draft, str):
        return {"id": draft, "status": "UNREADABLE"}
    try:
        plan = draft.parsed()
    except FactoryError as exc:
        return {"id": draft.draft_id, "status": "UNREADABLE", "code": exc.code}
    asked, refusal = draft.status == ASKED, None
    try:  # a run would refuse; the page says so before anybody goes to a terminal
        egress_allowed(plan, settings)
    except FactoryError as exc:
        refusal = exc.code
    return {"id": draft.draft_id, "project_id": draft.project_id, "status": draft.status, "revision": draft.revision,
            "written_by": draft.written_by, "model": _shown(draft.model, 200) or None, "created_at": draft.created_at,
            "changed_at": draft.changed_at, "run_id": draft.run_id, "digest": plan.digest, "refusal": refusal,
            "command": f"pados factory approve {draft.draft_id}" if asked else None, "plan": _plan_view(plan)}


def _plan_view(plan: Plan) -> dict[str, Any]:
    """The text as it is stored: it goes back into the form. Drafts hold no invisible character (``draft_store``)."""
    return {"goal": plan.goal, "repository": _shown(Path(plan.repository).name, 120), "base": plan.base,
            "classification": plan.classification.value, "max_repairs": plan.max_repairs, "max_agent_calls": plan.max_agent_calls,
            "checks": [check.model_dump(mode="json") for check in plan.checks],
            "tasks": [{**task.model_dump(mode="json"), "reviewer": reviewer_of(task)} for task in plan.tasks]}


class PlanDesk:
    def __init__(self, settings: Any, session_scope: Callable[[Any], AbstractContextManager[Session]],
                 root: Callable[[], Path | None]) -> None:
        self._settings, self._sessions, self._root = settings, session_scope, root

    def _store(self) -> DraftStore:
        root = self._root()
        if root is None:
            raise WorkRefused("PADOS_HOME_UNAVAILABLE")
        return DraftStore(drafts_beside(root))

    def drafts(self) -> dict[str, Any]:
        if self._root() is None:
            return {"drafts": []}
        return {"drafts": [view for view in (draft_view(item, self._settings) for item in self._store().all()) if view["status"] != STARTED]}

    def one(self, draft_id: str) -> dict[str, Any]:
        try:
            return {"draft": draft_view(self._store().read(draft_id), self._settings)}
        except FactoryError as exc:
            raise refused(exc) from None

    def write(self, project_id: str, payload: DraftAsk) -> dict[str, Any]:
        goal = clean_text(payload.goal, limit=8000, code="PLAN_TEXT_NOT_VISIBLE", required=True, lines=True)
        store = self._store()
        with self._sessions(self._settings) as session:
            source = _source(session, project_id)
        checks = [Check(name=item.name, argv=tuple(item.argv), timeout_seconds=item.timeout_seconds) for item in payload.checks]
        checks = checks or [Check(name="tests", argv=DEFAULT_CHECK)]
        try:
            if payload.use_model:
                plan, model = self._proposed(project_id, goal, source, checks)
                made = store.create(project_id, plan.model_dump(mode="json", by_alias=True), written_by="MODEL", model=model)
            else:
                made = store.create(project_id, _blank(goal, source, checks), written_by="PERSON")
        except FactoryError as exc:
            if payload.use_model and exc.code != "DRAFT_LIMIT_REACHED":  # the goal was checked: the tasks are at fault
                raise WorkRefused(UNUSABLE) from None
            raise refused(exc) from None
        return {"draft": draft_view(made, self._settings)}

    def _proposed(self, project_id: str, goal: str, source: _Source, checks: list[Check]) -> tuple[Plan, str]:
        used: list[str] = []

        def chat(messages: tuple[dict[str, str], ...], schema: dict[str, Any]) -> str:
            text = "\n\n".join(item["content"] for item in messages)
            answer = ask(self._settings, self._sessions, project_id=project_id, purpose=PURPOSE, schema=schema,
                         prompt=lambda room: _within(text, room))
            used.append(answer.model)
            return answer.text

        try:
            plan = draft_plan(goal, repository=str(source.root), base=source.base, classification=source.level.value,
                              files=source.files, checks=checks, python=sys.executable, chat=chat)
        except QuestionFailed as exc:
            raise WorkRefused(exc.code, detail=exc.detail) from None
        except FactoryError:  # a task without a path, a circle of tasks, an id that repeats
            raise WorkRefused(UNUSABLE) from None
        return plan, used[0]

    def change(self, draft_id: str, payload: DraftEdit) -> dict[str, Any]:
        for text in (payload.goal, *(task.objective for task in payload.tasks)):
            clean_text(text, limit=8000, code="PLAN_TEXT_NOT_VISIBLE", required=True, lines=True)
        plan = payload.model_dump(mode="json", exclude={"revision"})
        return self._after(lambda store: store.change(draft_id, payload.revision, plan=plan))

    def submit(self, draft_id: str, revision: int) -> dict[str, Any]:
        def ask_person(store: DraftStore) -> Draft:
            with self._sessions(self._settings) as session:
                refuse_raised_level(session, store.read(draft_id).parsed())
            return store.change(draft_id, revision, status=ASKED)

        return self._after(ask_person)

    def _after(self, act: Callable[[DraftStore], Draft]) -> dict[str, Any]:
        try:
            return {"draft": draft_view(act(self._store()), self._settings)}
        except FactoryError as exc:
            raise refused(exc) from None

    def delete(self, draft_id: str, revision: int) -> dict[str, Any]:
        try:
            self._store().delete(draft_id, revision)
        except FactoryError as exc:
            raise refused(exc) from None
        return {"deleted": True}


def _within(text: str, room: int) -> str:
    """The question ends with the list of files, so a list that is too long loses its end, never the goal."""
    while estimate_tokens(text) > room and "\n" in text and len(text) > 1000:
        text = text[: int(len(text) * 0.9)].rsplit("\n", 1)[0]
    return text


def _blank(goal: str, source: _Source, checks: list[Check]) -> dict[str, Any]:
    return {"schema": PLAN_SCHEMA, "goal": goal, "repository": str(source.root), "base": source.base,
            "classification": source.level.value, "python": sys.executable,
            "checks": [check.model_dump(mode="json") for check in checks],
            "tasks": [{"task_id": "task-1", "objective": goal, "paths": ["src/", "tests/"], "checks": [check.name for check in checks]}]}

