# SPDX-License-Identifier: AGPL-3.0-only
"""Where project knowledge lives, and an honest answer when it is not usable yet.

Knowledge uses the corpus database of the normal product configuration (``PADOS_CORPUS_DATABASE_NAME`` on the same
server as the operational one) and the operator artifact folder. Nothing is created or migrated from the browser: when
the database is missing or older, the page says so and names the command that fixes it.
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

import psycopg

from pados.config import Settings, artifact_root, lane_settings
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
from pados.install.database import Lane, LaneState, lane_status, managed_lanes
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.references import InDatabase, is_digest, mentioned, places_in_files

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

    def storage_left(self, project: UUID) -> int | None:
        """Bytes the storage policy leaves for this project's original files, or None without a budget."""
        ...

    def mentioned(self, project: UUID, names: Collection[str]) -> set[str]:
        """Which of these ids, and of these digests in this project, the records outside the corpus database name
        (``references``)."""
        ...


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

    def storage_left(self, project: UUID) -> int | None:
        from pados.control.resource_summary import load_policy
        from pados.operations.storage_usage import project_bytes

        budget = load_policy(self._settings)[0].budget.project_budget_bytes.get(str(project))
        if budget is None:
            return None
        with session_scope(operational_settings(configuration(self._settings), self._settings)) as session:
            return budget - project_bytes(session, self._settings, str(project))

    def mentioned(self, project: UUID, names: Collection[str]) -> set[str]:
        """Files first and databases last: a result is a record only when its row is committed, after its file."""
        roots = [artifact_root(self._settings) / "worker_jobs"]
        if roots[0].is_symlink() or roots[0].is_junction():  # the owner names the folder around it, never this one
            raise KnowledgeError("KNOWLEDGE_REFERENCES_UNKNOWN")
        if self._settings.product_object_root:
            roots.append(Path(self._settings.product_object_root).expanduser().resolve())
        in_files = places_in_files(roots, names)
        records: list[InDatabase] = []
        for lane in managed_lanes(self._settings):
            if lane.name == "corpus" or lane_status(self._settings, lane).state is LaneState.DATABASE_MISSING:
                continue
            with session_scope(lane_settings(self._settings, lane.database)) as session:
                records.append(mentioned(session, project, names))
        own = {name for item in records for name in item.digests | item.jobs}
        return {name for item in records for name in item.found} | {
            name for name, places in in_files.items() if not is_digest(name) or places & own}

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
