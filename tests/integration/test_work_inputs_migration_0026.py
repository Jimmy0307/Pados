# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name and requested as a test parameter
"""Migration 20261224_0026 (typed task inputs): existing tasks keep their rows, an older program can go on writing.

Uses the disposable database named by PADOS_FC_MIGRATION_TEST_DATABASE (loopback only), like the other migration tests.
"""
from __future__ import annotations

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from tests.integration.test_work_drafts_migration_0024 import (  # noqa: F401 - the engine fixture is requested by name
    _alembic,
    _draft,
    _goal,
    engine,
    pytestmark,
)

HEAD, PREVIOUS = "20261224_0026", "20261224_0025_planning"


def _inputs(engine: Engine, goal_id: str) -> list[object]:
    with engine.connect() as connection:
        return list(connection.execute(text("SELECT work_inputs FROM project_task_drafts WHERE project_goal_id = "
                                            "CAST(:g AS uuid)"), {"g": goal_id}).scalars())


def _columns(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text("SELECT count(*) FROM information_schema.columns WHERE table_name = "
                                           "'project_task_drafts' AND column_name = 'work_inputs'")).scalar_one())


def test_the_column_is_added_with_a_default_and_dropped_again(engine: Engine) -> None:
    _alembic("upgrade", PREVIOUS)
    if _columns(engine):
        _alembic("downgrade", PREVIOUS)
    project_id, goal_id = _goal(engine)
    _draft(engine, project_id, goal_id)

    _alembic("upgrade", HEAD)
    _draft(engine, project_id, goal_id)  # the statement of a program that does not know the column
    assert _inputs(engine, goal_id) == [{}, {}]
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text("UPDATE project_task_drafts SET work_inputs = '[]' WHERE project_goal_id = "
                                "CAST(:g AS uuid)"), {"g": goal_id})

    _alembic("downgrade", PREVIOUS)
    assert _columns(engine) == 0
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM project_task_drafts WHERE project_goal_id = "
                                       "CAST(:g AS uuid)"), {"g": goal_id}).scalar_one() == 2
    _alembic("upgrade", HEAD)
    assert _inputs(engine, goal_id) == [{}, {}]
