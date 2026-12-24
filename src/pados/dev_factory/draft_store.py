# SPDX-License-Identifier: AGPL-3.0-only
"""Plans that were written in the Control Center and wait for a person at a terminal.

A draft allows nothing. The page can write one, change it and ask for approval; only ``pados factory approve`` at a real
terminal, with a typed confirmation, makes a run of it. That command shows and starts the document it read, and refuses
if the file changed while the person was reading.

The page chooses the goal, the tasks, the check commands and the limits. The repository, the commit, the classification
and the interpreter come from the server: the interpreter runs outside the sandbox once, and a page must not name it.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pados.connectivity.storage import atomic_write_json, read_json, store_lock
from pados.dev_factory.journal import ISSUE
from pados.dev_factory.plan import MAX_PLAN_BYTES, FactoryError, Plan, parse_plan
from pados.extensions.text import visible

DRAFT_SCHEMA = "pados.dev-factory.draft.v1"
OPEN, ASKED, STARTED = "DRAFT", "WAITING_FOR_APPROVAL", "STARTED"
DRAFTS_MAX = 100
# The task of a draft whose goal only quotes somebody else. The placeholder must be replaced before approval is asked for.
NOT_WRITTEN = "Not written yet: say here in your own words what should be changed."
ORIGINS = ("PERSON", "MODEL", ISSUE)  # who proposed the tasks first; ISSUE: the draft started from a GitHub issue
EDITABLE = frozenset({"goal", "tasks", "checks", "max_repairs", "max_agent_calls", "agent_timeout_seconds", "check_memory_mib"})
_ID = re.compile(r"^[0-9a-f]{12}$")


@dataclass(frozen=True)
class Draft:
    draft_id: str
    project_id: str
    plan: dict[str, Any]
    status: str = OPEN
    revision: int = 1
    written_by: str = field(kw_only=True)  # one of ORIGINS, never changed. No default: every version wrote it, so a file without it was altered
    model: str = ""
    created_at: str = ""
    changed_at: str = ""
    run_id: str | None = None

    def __post_init__(self) -> None:
        if self.written_by not in ORIGINS:
            raise FactoryError("DRAFT_UNREADABLE")

    def parsed(self) -> Plan:
        return parse_plan(self.plan)


def drafts_beside(runs: Path) -> Path:
    return runs.parent / "factory-drafts"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _readable(value: object) -> None:
    """A page can not show a character that draws nothing, so a plan written there can not hold one."""
    if isinstance(value, str):
        if any(not visible(ch) and ch != "\n" for ch in value):
            raise FactoryError("PLAN_TEXT_NOT_VISIBLE")
    elif isinstance(value, Mapping):
        for key, item in value.items():
            _readable(key)
            _readable(item)
    elif isinstance(value, list | tuple):
        for item in value:
            _readable(item)


def _checked(plan: Mapping[str, Any]) -> dict[str, Any]:
    parsed = parse_plan(dict(plan))
    made = parsed.model_dump(mode="json", by_alias=True)
    _readable({key: made[key] for key in ("goal", "tasks", "checks")})
    if len(json.dumps(made).encode()) > MAX_PLAN_BYTES:
        raise FactoryError("PLAN_INVALID")
    return made


def _plain(text: str) -> str:
    return re.sub(r"[\s.\u3002\uff0e]+", "", text).casefold()


def _is_written(objective: str, goal: str, written_by: str) -> bool:
    """Whether the placeholder was replaced by something else than the text of the issue. No proof that a person wrote it."""
    if _plain(objective) == _plain(NOT_WRITTEN) or all(line.lstrip().startswith(">") for line in objective.splitlines() if line.strip()):
        return False
    return written_by != ISSUE or _plain(objective) != _plain(goal)  # in a person's own draft the task may be the goal


class DraftStore:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _path(self, draft_id: str) -> Path:
        if not _ID.fullmatch(draft_id):
            raise FactoryError("DRAFT_NOT_FOUND")
        return self.folder / f"{draft_id}.json"

    def read(self, draft_id: str) -> Draft:
        path = self._path(draft_id)
        if not path.is_file():
            raise FactoryError("DRAFT_NOT_FOUND")
        document = read_json(path)
        if not isinstance(document, dict) or document.pop("schema", None) != DRAFT_SCHEMA:
            raise FactoryError("DRAFT_UNREADABLE")
        try:
            found = Draft(**document)
        except TypeError:
            raise FactoryError("DRAFT_UNREADABLE") from None
        if found.draft_id != draft_id or not isinstance(found.plan, dict):
            raise FactoryError("DRAFT_UNREADABLE")
        return found

    def _write(self, draft: Draft) -> Draft:
        atomic_write_json(self._path(draft.draft_id), {"schema": DRAFT_SCHEMA, **asdict(draft)})
        return draft

    def _ids(self) -> list[str]:
        try:
            return [item.stem for item in self.folder.glob("*.json") if _ID.fullmatch(item.stem)]
        except OSError:
            return []

    def all(self) -> list[Draft | str]:
        """Newest first. One that can not be read is its id, so that a page can say so."""
        found: list[Draft | str] = []
        for draft_id in self._ids():
            try:
                found.append(self.read(draft_id))
            except FactoryError:
                found.append(draft_id)
        return sorted(found, key=lambda item: item if isinstance(item, str) else item.changed_at, reverse=True)

    def create(self, project_id: str, plan: Mapping[str, Any], *, written_by: str, model: str = "") -> Draft:
        if len(self._ids()) >= DRAFTS_MAX:
            raise FactoryError("DRAFT_LIMIT_REACHED")
        made = _checked(plan)
        return self._write(Draft(uuid4().hex[:12], project_id, made, written_by=written_by, model=model,
                                 created_at=_now(), changed_at=_now()))

    def change(self, draft_id: str, revision: int, *, plan: Mapping[str, Any] | None = None, status: str | None = None) -> Draft:
        """One change of the draft the person saw. A changed plan is a new question, so an earlier request ends."""
        with store_lock(self._path(draft_id)):
            now = self._current(draft_id, revision)
            if plan is not None:
                if set(plan) - EDITABLE:
                    raise FactoryError("PLAN_FIELD_NOT_EDITABLE")
                now = replace(now, plan=_checked({**now.plan, **plan}), status=OPEN)
            if status == ASKED:
                asked = _checked(now.plan)
                if not all(_is_written(item["objective"], asked["goal"], now.written_by) for item in asked["tasks"]):
                    raise FactoryError("PLAN_TASK_NOT_WRITTEN")
            return self._write(replace(now, status=status or now.status, revision=now.revision + 1, changed_at=_now()))

    def _current(self, draft_id: str, revision: int) -> Draft:
        now = self.read(draft_id)
        if now.status == STARTED:
            raise FactoryError("DRAFT_ALREADY_STARTED")
        if now.revision != revision:
            raise FactoryError("DRAFT_CHANGED_SINCE_READ")
        return now

    def delete(self, draft_id: str, revision: int) -> None:
        with store_lock(self._path(draft_id)):
            self._current(draft_id, revision)
            self._path(draft_id).unlink()

    def started(self, seen: Draft, run_id: str, start: Callable[[], None]) -> Draft:
        """Start exactly what the person read and note the run. Refused if the file is no longer that."""
        with store_lock(self._path(seen.draft_id)):
            if self.read(seen.draft_id) != seen or seen.status != ASKED:
                raise FactoryError("DRAFT_CHANGED_SINCE_READ")
            start()
            return self._write(replace(seen, status=STARTED, run_id=run_id, revision=seen.revision + 1, changed_at=_now()))
