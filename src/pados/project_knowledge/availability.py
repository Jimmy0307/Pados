# SPDX-License-Identifier: AGPL-3.0-only
"""Where project knowledge lives, and an honest answer when it is not usable yet.

Knowledge uses the corpus database of the normal product configuration (``PADOS_CORPUS_DATABASE_NAME`` on the same
server as the operational one) and the operator artifact folder. Nothing is created or migrated from the browser: when
the database is missing or older, the page says so and names the command that fixes it.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

import psycopg

from pados.config import Settings
from pados.corpus.operator_config import (
    OperatorConfiguration,
    OperatorConfigurationError,
    corpus_settings,
    operational_settings,
    resolve_operator_configuration,
)
from pados.corpus.project_context import ProjectContextProjectionBlocked, ensure_project_context_projection
from pados.db import session_scope
from pados.enterprise.classification import DataClassification
from pados.install.database import Lane, LaneState, lane_status
from pados.project_knowledge.errors import KnowledgeError

# state of the corpus database -> what a person should do
NEXT_STEP = {
    LaneState.DATABASE_MISSING: "CREATE_DATABASE", LaneState.UNINITIALIZED: "MIGRATE_DATABASE",
    LaneState.UPGRADE_AVAILABLE: "MIGRATE_DATABASE", LaneState.AUTHENTICATION_FAILED: "CHECK_LOGIN",
    LaneState.UNREACHABLE: "START_DATABASE", LaneState.INCOMPATIBLE: "CHECK_VERSION"}
COMMANDS = {"CREATE_DATABASE": "python -m pados.install migrate --create-databases",
            "MIGRATE_DATABASE": "python -m pados.install migrate"}


@dataclass(frozen=True)
class Availability:
    ready: bool
    reason: str
    next_step: str | None = None

    def view(self) -> dict[str, Any]:
        return {"state": "READY" if self.ready else "NOT_CONFIGURED", "reason": self.reason,
                "next_step": self.next_step, "command": COMMANDS.get(self.next_step or "")}


class ProjectAuthority(Protocol):
    """The operational project a document is added to. Knowledge never decides which projects exist."""

    def level(self, project: UUID) -> DataClassification: ...

    def project_into_corpus(self, project: UUID) -> None: ...


def configuration(settings: Settings) -> OperatorConfiguration:
    try:
        return resolve_operator_configuration(settings)
    except OperatorConfigurationError:
        raise KnowledgeError("KNOWLEDGE_NOT_CONFIGURED") from None


def availability(settings: Settings) -> Availability:
    try:
        config = configuration(settings)
    except KnowledgeError:
        return Availability(False, "CONFIGURATION_INVALID", "CHECK_CONFIGURATION")
    lane = Lane("corpus", config.corpus_database, config.corpus_revision)
    status = lane_status(corpus_settings(config, settings), lane)
    if status.state is LaneState.CURRENT:
        return Availability(True, status.state.value)
    return Availability(False, status.state.value, NEXT_STEP.get(status.state))


def staging_root(settings: Settings) -> Path:
    return configuration(settings).artifact_root / "knowledge-imports"


class OperationalProjects:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def level(self, project: UUID) -> DataClassification:
        from sqlalchemy import text

        config = configuration(self._settings)
        with session_scope(operational_settings(config, self._settings)) as session:
            row = session.execute(text("SELECT classification FROM projects WHERE id = :p"), {"p": project}).first()
        if row is None:
            raise KnowledgeError("KNOWLEDGE_PROJECT_NOT_FOUND")
        try:
            return DataClassification(str(row[0] or "").strip().upper())
        except ValueError:
            return DataClassification.RESTRICTED  # an unknown level is the strictest one

    def project_into_corpus(self, project: UUID) -> None:
        """The corpus database holds a read copy of the project row, which the associations refer to."""
        config = configuration(self._settings)

        def connect(database: str) -> psycopg.Connection[Any]:
            return psycopg.connect(host=config.database_host, port=config.database_port, dbname=database,
                                   user=config.database_user, password=config.database_password,
                                   connect_timeout=config.timeout_seconds)

        try:
            ensure_project_context_projection(
                project_id=str(project), operational_database=config.operational_database,
                corpus_database=config.corpus_database, operational_revision=config.operational_revision,
                connect=connect)
        except ProjectContextProjectionBlocked:
            raise KnowledgeError("KNOWLEDGE_PROJECT_NOT_FOUND") from None
