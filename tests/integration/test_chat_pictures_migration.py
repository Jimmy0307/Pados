# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name and requested as a test parameter
"""Migration 20261224_0028_pictures (pictures of a conversation): additive, removed with its conversation, reversible.

Uses the disposable database named by PADOS_FC_MIGRATION_TEST_DATABASE (loopback only), like the other migration tests.
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from tests.integration.test_work_drafts_migration_0024 import (  # noqa: F401 - the engine fixture is requested by name
    _alembic,
    engine,
    pytestmark,
)

HEAD, PREVIOUS = "20261224_0028_pictures", "20261224_0027_schedules"


def _conversation(engine: Engine) -> str:
    project = str(uuid4())
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO projects(id, name, root_path, classification) VALUES "
                                "(CAST(:id AS uuid), :n, :n, 'internal')"), {"id": project, "n": f"pictures-{project}"})
        return str(connection.execute(text("INSERT INTO chat_conversations(project_id, title) VALUES "
                                           "(CAST(:p AS uuid), 'before') RETURNING id::text"), {"p": project}).scalar_one())


def _picture(engine: Engine, conversation: str, *, size: int = 3, kind: str = "image/png", origin: str = "UPLOAD") -> None:
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO chat_pictures(conversation_id, name, origin, media_type, width, height, size_bytes, sha256, "
            "source_sha256, data) VALUES (CAST(:c AS uuid), 'a.png', :origin, :kind, 1, 1, :size, :h, :h, 'abc')"),
            {"c": conversation, "h": uuid4().hex * 2, "size": size, "kind": kind, "origin": origin})


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def test_the_table_is_added_bounded_and_dropped_again(engine: Engine) -> None:
    _alembic("upgrade", HEAD)
    _alembic("downgrade", PREVIOUS)
    conversation = _conversation(engine)
    _alembic("upgrade", HEAD)
    _picture(engine, conversation)
    for wrong in ({"size": 4}, {"kind": "image/svg+xml"}, {"origin": "MODEL"}):  # a made picture must say who made it
        with pytest.raises(IntegrityError):
            _picture(engine, conversation, **wrong)  # type: ignore[arg-type]
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM chat_conversations WHERE id = CAST(:c AS uuid)"), {"c": conversation})
    assert _count(engine, "chat_pictures") == 0

    kept = _conversation(engine)
    _picture(engine, kept)
    _alembic("downgrade", PREVIOUS)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT to_regclass('chat_pictures')")).scalar_one() is None
        assert connection.execute(text("SELECT count(*) FROM chat_conversations WHERE id = CAST(:c AS uuid)"),
                                  {"c": kept}).scalar_one() == 1
    _alembic("upgrade", HEAD)
    assert _count(engine, "chat_pictures") == 0
