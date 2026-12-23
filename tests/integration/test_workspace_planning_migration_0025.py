# SPDX-License-Identifier: AGPL-3.0-only
"""Migration 20261224_0025_planning: upgrade with existing tasks, use, downgrade, upgrade again.

Uses the disposable database named by PADOS_FC_MIGRATION_TEST_DATABASE (loopback only), like the other migration tests.
"""
from __future__ import annotations

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from tests.integration.test_work_drafts_migration_0024 import (  # noqa: F401 - ``engine`` is a fixture
    ROOT,
    _alembic,
    _draft,
    _goal,
    engine,
    pytestmark,
)

HEAD = "20261224_0025_planning"
PREVIOUS = str(ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_revision(HEAD).down_revision)
TABLES = {"project_milestones", "project_goal_schedules", "project_item_links"}
COLUMNS = {"start_date", "due_date", "priority", "milestone_id", "owner_label"}


def _made(engine: Engine) -> tuple[set[str], set[str]]:  # noqa: F811
    with engine.connect() as connection:
        tables = set(connection.execute(text("SELECT tablename FROM pg_tables")).scalars())
        columns = set(connection.execute(text("SELECT column_name FROM information_schema.columns "
                                              "WHERE table_name = 'project_task_drafts'")).scalars())
    return tables & TABLES, columns & COLUMNS


def _tasks(engine: Engine, goal_id: str, columns: str) -> list[tuple[object, ...]]:  # noqa: F811
    with engine.connect() as connection:
        found = connection.execute(text(f"SELECT {columns} FROM project_task_drafts "
                                        "WHERE project_goal_id = CAST(:g AS uuid)"), {"g": goal_id})
        return [tuple(row) for row in found]


def test_planning_columns_come_and_go_without_touching_the_tasks(engine: Engine) -> None:  # noqa: F811
    _alembic("upgrade", PREVIOUS)
    if _made(engine) != (set(), set()):
        _alembic("downgrade", PREVIOUS)
    project_id, goal_id = _goal(engine)
    _draft(engine, project_id, goal_id)

    _alembic("upgrade", HEAD)
    assert _made(engine) == (TABLES, COLUMNS)
    assert _tasks(engine, goal_id, "title, start_date, due_date, priority, milestone_id, owner_label") == [
        ("a task", None, None, "NORMAL", None, "")]
    _draft(engine, project_id, goal_id)  # a writer that does not know the new columns still works
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text("UPDATE project_task_drafts SET start_date = '2027-01-02', due_date = '2027-01-01' "
                                "WHERE project_goal_id = CAST(:g AS uuid)"), {"g": goal_id})

    _alembic("downgrade", PREVIOUS)
    assert _made(engine) == (set(), set())
    assert _tasks(engine, goal_id, "title") == [("a task",), ("a task",)]

    _alembic("upgrade", HEAD)
    assert _made(engine) == (TABLES, COLUMNS)


def test_a_link_can_not_name_a_task_of_another_goal(engine: Engine) -> None:  # noqa: F811
    _alembic("upgrade", HEAD)
    first, second = _goal(engine), _goal(engine)
    _draft(engine, *first)
    insert = text("INSERT INTO project_item_links(relation, from_project_id, from_goal_id, from_task_id, to_project_id, "
                  "to_goal_id) SELECT 'DEPENDS_ON', CAST(:p AS uuid), CAST(:g AS uuid), t.id, CAST(:p AS uuid), "
                  "CAST(:o AS uuid) FROM project_task_drafts t WHERE t.project_goal_id = CAST(:own AS uuid)")
    with engine.begin() as connection:
        connection.execute(insert, {"p": first[0], "g": first[1], "o": second[1], "own": first[1]})
    with pytest.raises(IntegrityError), engine.begin() as connection:  # the same link twice
        connection.execute(insert, {"p": first[0], "g": first[1], "o": second[1], "own": first[1]})
    with pytest.raises(IntegrityError), engine.begin() as connection:  # the task belongs to the first goal
        connection.execute(insert, {"p": second[0], "g": second[1], "o": first[1], "own": first[1]})
