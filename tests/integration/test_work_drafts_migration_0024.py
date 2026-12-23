# SPDX-License-Identifier: AGPL-3.0-only
"""Migration 20261223_0024 (task drafts): upgrade with existing goals, use, downgrade, upgrade again.

Uses the disposable database named by PADOS_FC_MIGRATION_TEST_DATABASE (loopback only), like the other migration tests.
"""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, text

from pados.config import get_settings, lane_settings

DATABASE = os.environ.get("PADOS_FC_MIGRATION_TEST_DATABASE", "")
pytestmark = pytest.mark.skipif(not DATABASE, reason="set PADOS_FC_MIGRATION_TEST_DATABASE")
ROOT = Path(__file__).resolve().parents[2]
HEAD = "20261223_0024"
PREVIOUS = str(ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_revision(HEAD).down_revision)
TABLES = {"project_task_drafts", "project_task_draft_dependencies"}


def _alembic(*args: str) -> None:
    done = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, "PADOS_DB_NAME": DATABASE}, check=False)
    assert done.returncode == 0, done.stderr[-2000:]


@pytest.fixture
def engine() -> Iterator[Engine]:
    settings = get_settings()
    if settings.db_host not in {"127.0.0.1", "localhost"} or not DATABASE.startswith("pados_fc_migration"):
        pytest.fail("migration test requires a dedicated loopback pados_fc_migration_* database")
    made = create_engine(lane_settings(settings, DATABASE).database_url)
    yield made
    made.dispose()


def _tables(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        return TABLES & set(connection.execute(text("SELECT tablename FROM pg_tables")).scalars())


def _goal(engine: Engine) -> tuple[str, str]:
    project_id = str(uuid4())
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO projects(id, name, root_path, classification) VALUES "
                                "(CAST(:id AS uuid), :name, :root, 'internal')"),
                           {"id": project_id, "name": f"migration-0024-{project_id}", "root": f"/tmp/{project_id}"})
        goal_id = connection.execute(text(
            "INSERT INTO project_goals(project_id, version, objective, desired_outcomes, success_criteria, "
            "risk_budget, execution_budget, time_horizon_seconds, planning_horizon, status, content_hash, "
            "idempotency_key) VALUES (CAST(:p AS uuid), 1, 'before', '[]', '[]', '{}', '{}', 60, 'BOUNDED', 'DRAFT', "
            ":h, 'k') RETURNING id::text"), {"p": project_id, "h": "a" * 64}).scalar_one()
    return project_id, str(goal_id)


def _draft(engine: Engine, project_id: str, goal_id: str) -> None:
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO project_task_drafts(project_id, project_goal_id, title, position, content_hash, "
            "idempotency_key) VALUES (CAST(:p AS uuid), CAST(:g AS uuid), 'a task', 0, :h, :k)"),
            {"p": project_id, "g": goal_id, "h": "b" * 64, "k": str(uuid4())})


def test_upgrade_with_existing_rows_then_downgrade_and_upgrade_again(engine: Engine) -> None:
    _alembic("upgrade", PREVIOUS)
    if _tables(engine):
        _alembic("downgrade", PREVIOUS)
    assert _tables(engine) == set()
    project_id, goal_id = _goal(engine)

    _alembic("upgrade", HEAD)
    assert _tables(engine) == TABLES
    _draft(engine, project_id, goal_id)

    _alembic("downgrade", PREVIOUS)
    assert _tables(engine) == set()
    with engine.connect() as connection:  # what existed before is untouched
        kept = connection.execute(text("SELECT objective, status, content_hash FROM project_goals "
                                       "WHERE id = CAST(:g AS uuid)"), {"g": goal_id}).one()
    assert tuple(kept) == ("before", "DRAFT", "a" * 64)

    _alembic("upgrade", HEAD)
    _draft(engine, project_id, goal_id)
