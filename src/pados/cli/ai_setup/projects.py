# SPDX-License-Identifier: AGPL-3.0-only
"""Choosing projects by number and name."""
from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from uuid import UUID

from pados.cli.ai_setup.dialogue import Dialogue, LeftSetup
from pados.config import Settings
from pados.control.service import list_projects
from pados.corpus.associations import project_classification
from pados.db import session_scope
from pados.enterprise.classification import DataClassification


@dataclass(frozen=True)
class Project:
    project_id: str
    name: str
    level: DataClassification


def load_projects(settings: Settings) -> tuple[Project, ...]:
    with session_scope(settings) as session:
        return tuple(Project(str(row["id"]), str(row["name"]), project_classification(session, UUID(str(row["id"]))))
                     for row in list_projects(session))


def choose_projects(dialogue: Dialogue, settings: Settings, allowed: Collection[str]) -> tuple[Project, ...]:
    projects = load_projects(settings)
    if not projects:
        dialogue.say("projects.none")
        raise LeftSetup

    def shown(item: Project) -> str:
        notes = [dialogue.text(f"level.{item.level.value}")]
        if item.project_id in allowed or "*" in allowed:
            notes.append(dialogue.text("projects.already"))
        return f"{item.name}（{dialogue.names(notes)}）" if dialogue.language == "zh-TW" else f"{item.name} ({dialogue.names(notes)})"

    return tuple(projects[at] for at in dialogue.choose_some("projects.title", [shown(item) for item in projects]))


def within(dialogue: Dialogue, projects: Sequence[Project], ceiling: DataClassification) -> tuple[Project, ...]:
    """The projects that a permission up to this level reaches. The others are named and are no part of it."""
    above = [item.name for item in projects if not ceiling.permits(item.level)]
    if above:
        dialogue.say("projects.too_high", projects=dialogue.names(above), level=dialogue.text(f"level.{ceiling.value}"))
    if len(above) == len(projects):
        dialogue.say("projects.none_left")
        raise LeftSetup
    return tuple(item for item in projects if ceiling.permits(item.level))


def project_names(dialogue: Dialogue, settings: Settings, ids: Iterable[str]) -> dict[str, str]:
    """A name for every id of a permission, also for all projects and for one that is not there any more."""
    known = {item.project_id: item.name for item in load_projects(settings)}
    known["*"] = dialogue.text("projects.every")
    return {item: known.get(item) or dialogue.text("projects.gone", project=item) for item in ids}
