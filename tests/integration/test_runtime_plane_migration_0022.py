# SPDX-License-Identifier: AGPL-3.0-only
"""Migration 20261223_0022: upgrade over existing rows, the promises its constraints keep, downgrade, re-upgrade.

Uses the dedicated disposable database named by PADOS_FC_MIGRATION_TEST_DATABASE (loopback only), like 0017 and 0018.
"""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from pados.config import get_settings, lane_settings

DATABASE = os.environ.get("PADOS_FC_MIGRATION_TEST_DATABASE", "")
pytestmark = pytest.mark.skipif(not DATABASE, reason="set PADOS_FC_MIGRATION_TEST_DATABASE")
ROOT = Path(__file__).resolve().parents[2]
PREVIOUS, HEAD = "20261101_0020", "20261223_0022"
TABLES = {"chat_conversations", "chat_messages", "model_usage", "model_prices"}


def _alembic(*args: str) -> None:
    done = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, "PADOS_DB_NAME": DATABASE}, check=False)
    assert done.returncode == 0, done.stderr[-2000:]


@pytest.fixture
def engine() -> Iterator[Engine]:
    settings = get_settings()
    if settings.db_host not in {"127.0.0.1", "localhost"} or not DATABASE.startswith("pados_fc_migration"):
        pytest.fail("migration test requires a dedicated loopback pados_fc_migration_* database")
    created = create_engine(lane_settings(settings, DATABASE).database_url)
    yield created
    created.dispose()


def _tables(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        return TABLES & set(connection.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")).scalars())


def _project(engine: Engine) -> str:
    project_id = str(uuid4())
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO projects(id, name, root_path, classification) VALUES "
                                "(CAST(:id AS uuid), :name, :root, 'internal')"),
                           {"id": project_id, "name": f"m22-{project_id}", "root": f"/tmp/{project_id}"})
        connection.execute(text("INSERT INTO control_messages(project_id, body, idempotency_key) VALUES (CAST(:id AS uuid), 'kept', 'm22')"),
                           {"id": project_id})
    return project_id


def _refused(engine: Engine, sql: str, values: dict[str, object]) -> None:
    with pytest.raises(DBAPIError), engine.begin() as connection:
        connection.execute(text(sql), values)


MESSAGE = ("INSERT INTO chat_messages(conversation_id, seq, role, state, reply_to) VALUES "
           "(CAST(:c AS uuid), :seq, :role, :state, CAST(:reply AS uuid)) RETURNING id::text")
USAGE = ("INSERT INTO model_usage(provider_id, provider_kind, model_name, project_id, purpose, outcome, input_tokens, "
         "input_basis, output_basis, duration_basis, cost, cost_basis) VALUES ('p', 'ollama', 'm', CAST(:p AS uuid), "
         "'CHAT', 'SUCCEEDED', :tokens, :basis, 'UNKNOWN', 'UNKNOWN', :cost, :cost_basis)")


def _exercise(engine: Engine, project_id: str) -> None:
    with engine.begin() as connection:
        conversation = str(connection.execute(text(
            "INSERT INTO chat_conversations(project_id, title) VALUES (CAST(:p AS uuid), 't') RETURNING id::text"),
            {"p": project_id}).scalar_one())
        question = str(connection.execute(text(MESSAGE), {"c": conversation, "seq": 1, "role": "user",
                                                          "state": "COMPLETE", "reply": None}).scalar_one())
        connection.execute(text(MESSAGE), {"c": conversation, "seq": 2, "role": "assistant", "state": "STREAMING",
                                           "reply": question})
        connection.execute(text(USAGE), {"p": project_id, "tokens": 5, "basis": "MEASURED", "cost": None,
                                         "cost_basis": "UNKNOWN"})
    second = {"c": conversation, "seq": 3, "role": "assistant", "state": "QUEUED", "reply": question}
    _refused(engine, MESSAGE, second)  # one answer at a time
    _refused(engine, MESSAGE, {**second, "state": "COMPLETE", "reply": None})
    _refused(engine, MESSAGE, {**second, "role": "user", "state": "FAILED", "reply": None})
    usage: dict[str, object] = {"p": project_id, "tokens": 5, "basis": "UNKNOWN", "cost": None, "cost_basis": "UNKNOWN"}
    _refused(engine, USAGE, usage)  # a number without a basis
    _refused(engine, USAGE, {**usage, "tokens": None, "cost": 1, "cost_basis": "MEASURED"})  # a cost without a price


def test_upgrade_with_rows_constraints_downgrade_and_reupgrade(engine: Engine) -> None:
    _alembic("upgrade", PREVIOUS)
    if _tables(engine):
        _alembic("downgrade", PREVIOUS)
    assert _tables(engine) == set()
    project_id = _project(engine)
    _alembic("upgrade", HEAD)
    assert _tables(engine) == TABLES
    _exercise(engine, project_id)
    _alembic("downgrade", PREVIOUS)
    assert _tables(engine) == set()
    _alembic("upgrade", HEAD)
    assert _tables(engine) == TABLES
    with engine.connect() as connection:
        kept = connection.execute(text("SELECT body FROM control_messages WHERE project_id = CAST(:p AS uuid)"),
                                  {"p": project_id}).scalar_one()
    assert kept == "kept"
