# SPDX-License-Identifier: AGPL-3.0-only
"""What the project of a run is NOW: its level and its state, read again before anything of it is sent out.

The plan holds the level that the project had when the plan was written. A project can be raised, archived or deleted
after that, also while a run works. So the projects are read right before each call of a worker or a reviewer and before
a push to GitHub. The strictest of the plan's level and the levels that are found decides. When the answer is no, or
there is no answer, nothing is sent; the attempt does not count and the run can go on after a person changed that.

Every project counts that is registered for the repository's folder, for one around it, or for one inside it, because an
agent may ask for any file, and every one that a skill of the plan was enabled for. The run remembers all of them, so
that one that was deleted is not taken for one that never was. Without a project the plan's own level stays: then the person
who approved the plan answers for it. A clone or a worktree in another folder is not recognised.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.config import Settings
from pados.db.engine import session_scope
from pados.dev_factory.journal import Journal
from pados.dev_factory.plan import FactoryError, Plan
from pados.enterprise.classification import DataClassification, parse_classification

RAISED, ARCHIVED, DELETED = "PROJECT_LEVEL_RAISED", "PROJECT_IS_ARCHIVED", "PROJECT_DELETED"
UNREADABLE = "PROJECT_LEVEL_UNREADABLE"
HELD = frozenset({RAISED, ARCHIVED, DELETED, UNREADABLE})
_ANSWER_MILLISECONDS = "5000"


@dataclass(frozen=True)
class Project:
    project_id: str
    root: str
    level: DataClassification
    archived: bool


Projects = Callable[[Settings], tuple[Project, ...]]


def _level(value: object) -> DataClassification:
    """An unknown level is the strictest one."""
    try:
        return parse_classification(value)
    except ValueError:
        return DataClassification.RESTRICTED


def projects_in(session: Session) -> tuple[Project, ...]:
    found = session.execute(text("SELECT id, root_path, classification, status FROM projects"), {}).mappings().all()
    return tuple(Project(str(row["id"]), str(row["root_path"]), _level(row["classification"]), row["status"] == "archived") for row in found)


def read_projects(settings: Settings) -> tuple[Project, ...]:
    """The projects as they are now. A database that does not answer is a refusal, never an empty list."""
    try:
        with session_scope(settings) as session:
            session.execute(text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": _ANSWER_MILLISECONDS})
            return projects_in(session)
    except Exception:  # noqa: BLE001 - whatever is wrong with the database: the level is not known, so nothing is sent
        raise FactoryError(UNREADABLE) from None


@dataclass(frozen=True)
class _Folder:
    """A folder by its name and by what the system says it is: one folder can have several names (network, long form)."""

    name: str
    identity: tuple[int, int] | None

    def same(self, other: _Folder) -> bool:
        return self.name == other.name or (self.identity is not None and self.identity == other.identity)


def _folder(path: Path) -> _Folder:
    try:
        found = path.stat()
    except OSError:
        return _Folder(os.path.normcase(path), None)
    return _Folder(os.path.normcase(path), (found.st_dev, found.st_ino) if found.st_ino else None)


def _ways(path: str) -> list[list[_Folder]]:
    """The folder and all around it, once as the path is written and once with every link followed. A folder that became a
    link is still a part of what is around its name, because the commit has its files."""
    if not Path(path).is_absolute():
        return []
    ways = {Path(os.path.abspath(path)): None, Path(os.path.realpath(path)): None}
    return [[_folder(item) for item in (way, *way.parents)] for way in ways]


def _concerned(plan: Plan, projects: Sequence[Project]) -> list[Project]:
    """Projects whose material a run of this plan can send: every one of its folder, around it or inside it, and those that
    its skills were enabled for. A nearer project does not replace one around it: a page can register a new one, and that
    must not take the stricter level away."""
    here = _ways(plan.repository)
    if not here:
        raise FactoryError("REPOSITORY_PATH_NOT_ABSOLUTE")
    skilled = {item.project_id for item in plan.skills}

    def within(inner: Sequence[Sequence[_Folder]], outer: Sequence[Sequence[_Folder]]) -> bool:
        return any(item.same(way[0]) for way in outer for chain in inner for item in chain)

    return [item for item in projects
            if item.project_id in skilled or within(here, place := _ways(item.root)) or within(place, here)]


def current(plan: Plan, known: Mapping[str, str], projects: Sequence[Project]) -> tuple[DataClassification, dict[str, str]]:
    """The strictest level, and the projects this run can send material of, by id with their folder. ``known``: those it
    had before. One of them that is gone is a refusal, unless its folder is registered again; no other one replaces it."""
    present, roots = {item.project_id for item in projects}, {os.path.normcase(item.root) for item in projects}
    needed = {**{item.project_id: "" for item in plan.skills}, **known}
    if any(project_id not in present and os.path.normcase(root) not in roots for project_id, root in needed.items()):
        raise FactoryError(DELETED)
    counted = {item.project_id: item for item in [*(item for item in projects if item.project_id in known), *_concerned(plan, projects)]}
    if any(item.archived for item in counted.values()):
        raise FactoryError(ARCHIVED)
    levels = [plan.classification, *(item.level for item in counted.values())]
    return max(levels, key=lambda level: level.rank), {key: known.get(key, item.root) for key, item in sorted(counted.items())}


def egress_allowed(plan: Plan, settings: Settings, level: DataClassification | None = None) -> None:
    """Both agents are cloud services and may ask for any file: the classification decides."""
    ceiling = parse_classification(settings.product_loop_cloud_max_classification or "PUBLIC")
    if ceiling is DataClassification.RESTRICTED or not ceiling.permits(plan.classification):
        raise FactoryError("CLOUD_EGRESS_CLASSIFICATION_REFUSED")
    if level is not None and not ceiling.permits(level):
        raise FactoryError(RAISED)


def allowed(plan: Plan, known: Mapping[str, str], projects: Sequence[Project],
            settings: Settings) -> tuple[DataClassification, dict[str, str]]:
    """``current``, if material of that level may leave this computer; a closed refusal otherwise."""
    level, own = current(plan, known, projects)
    egress_allowed(plan, settings, level)
    return level, own


class ProjectGate:
    """Asked right before every dispatch. Only the process that holds the run's lock may ask, because it notes the project."""

    def __init__(self, journal: Journal, settings: Settings, projects: Projects | None = None) -> None:
        self._journal, self._settings, self._projects = journal, settings, projects or read_projects

    def first(self, plan: Plan, project_id: str | None) -> dict[str, str]:
        """Before the run exists. ``project_id``: the project the plan was written for on the page."""
        return allowed(plan, {project_id: plan.repository} if project_id else {}, self._projects(self._settings), self._settings)[1]

    def level(self, plan: Plan) -> DataClassification:
        state = self._journal.state()
        known = state.get("projects", {})
        level, own = allowed(plan, known, self._projects(self._settings), self._settings)
        if own != known:
            self._journal.save({**state, "projects": own})
        return level
