# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name and requested as a test parameter
"""Migration 20261224_0027_schedules: upgrade, use, downgrade, upgrade again.

Uses the disposable database named by PADOS_FC_MIGRATION_TEST_DATABASE (loopback only), like the other migration tests.
"""
from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from tests.integration.test_work_drafts_migration_0024 import (  # noqa: F401 - the engine fixture is requested by name
    _alembic,
    _goal,
    engine,
    pytestmark,
)

HEAD, PREVIOUS = "20261224_0027_schedules", "20261224_0026"
TABLES = {"work_schedules", "work_schedule_runs"}


def _tables(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        return TABLES & set(connection.execute(text("SELECT tablename FROM pg_tables")).scalars())


def _schedule(engine: Engine, project_id: str, **change: Any) -> str:
    values = {"project": project_id, "rule": '{"repeat": "DAILY"}', "next": "2027-01-01T00:00:00Z", "status": "ACTIVE",
              "key": "k", **change}
    with engine.begin() as connection:
        return str(connection.execute(text("""
            INSERT INTO work_schedules(project_id, title, body, work_kind, work_inputs, inputs_digest, trigger_kind,
              time_rule, next_run_at, status, content_hash, idempotency_key)
            VALUES (CAST(:project AS uuid), 'a', '', 'CHECK_LINKS', '{}', 'd', 'TIME', CAST(:rule AS jsonb), :next, :status,
              'h', :key) RETURNING id::text"""), values).scalar_one())


def _run(engine: Engine, schedule: str, due: str, state: str = "MISSED", version: int | None = None) -> None:
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO work_schedule_runs(schedule_id, due_at, state, document_version) VALUES "
                                "(CAST(:s AS uuid), :due, :state, :version)"),
                           {"s": schedule, "due": due, "state": state, "version": version})


def test_upgrade_use_downgrade_and_upgrade_again(engine: Engine) -> None:
    _alembic("upgrade", PREVIOUS)
    if _tables(engine):
        _alembic("downgrade", PREVIOUS)
    project_id, _ = _goal(engine)
    _alembic("upgrade", HEAD)
    assert _tables(engine) == TABLES
    schedule = _schedule(engine, project_id)
    _run(engine, schedule, "2027-01-01T00:00:00Z", "ASKED")
    _run(engine, schedule, "2027-01-02T00:00:00Z")
    for refused in (lambda: _run(engine, schedule, "2027-01-02T00:00:00Z"),  # one row for a moment
                    lambda: _run(engine, schedule, "2027-01-03T00:00:00Z", "ASKED"),  # one open request
                    lambda: _schedule(engine, project_id),  # the same key
                    lambda: _schedule(engine, project_id, key="k2", next=None),  # active, and never due
                    lambda: _schedule(engine, project_id, key="k3", rule=None)):  # a time trigger without a time
        with pytest.raises(IntegrityError):
            refused()

    _alembic("downgrade", PREVIOUS)
    assert _tables(engine) == set()
    _alembic("upgrade", HEAD)
    assert _tables(engine) == TABLES
    with engine.connect() as connection:  # what was there before is still there
        assert connection.execute(text("SELECT count(*) FROM projects WHERE id = CAST(:p AS uuid)"),
                                  {"p": project_id}).scalar_one() == 1
