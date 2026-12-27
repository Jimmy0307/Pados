# SPDX-License-Identifier: AGPL-3.0-only
"""Choosing projects by number and name."""
from __future__ import annotations

from collections.abc import Collection, Sequence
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


def say_too_high(dialogue: Dialogue, projects: Sequence[Project], ceiling: DataClassification) -> None:
    """A permission up to a level does not reach a project above it, so the person hears it before agreeing."""
    above = [item.name for item in projects if not ceiling.permits(item.level)]
    if above:
        dialogue.say("projects.too_high", projects=dialogue.names(above), level=dialogue.text(f"level.{ceiling.value}"))
