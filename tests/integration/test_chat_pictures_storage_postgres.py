# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name and requested as a test parameter
"""A picture that a model made is stored in PostgreSQL only: a backup has it, and it goes with its conversation and project.

PADOS has no command that deletes a project and none that exports a conversation. What is shown here for a project is what
the schema does when its row goes.
"""
from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text

from pados.config import Settings
from pados.install import backup
from pados.pictures.contract import prepare, verified
from tests.integration.test_backup_restore_postgres import TOOLS, _sql
from tests.integration.test_chat_pictures_migration import (  # noqa: F401 - requested by name
    HEAD,
    _alembic,
    _conversation,
    _count,
    engine,
    pytestmark,
)
from tests.pictures.picture_samples import png

MADE_BY = {"provider_id": "painter", "model": "sd-turbo", "prompt": "a pump", "size": "256x256"}


def _made(engine: Engine, conversation: str) -> bytes:
    found = prepare(png(16, 16))
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO chat_pictures(conversation_id, name, origin, media_type, width, height, size_bytes, sha256, "
            "source_sha256, data, made_by) VALUES (CAST(:c AS uuid), 'made.png', 'MODEL', :type, 16, 16, :size, :sha, :sha, "
            ":data, CAST(:made AS jsonb))"),
            {"c": conversation, "type": found.media_type, "size": len(found.data), "sha": found.sha256, "data": found.data,
             "made": json.dumps(MADE_BY)})
    return found.data


def test_a_backup_brings_a_made_picture_back_with_its_label(engine: Engine, tmp_path: Path) -> None:
    _alembic("upgrade", HEAD)
    conversation = _conversation(engine)
    data = _made(engine, conversation)
    corpus, operational = f"bk_co_{uuid4().hex[:8]}", str(engine.url.database)
    (tmp_path / "artifacts").mkdir()
    settings = Settings().model_copy(update={
        "operational_database_name": operational, "db_name": operational, "corpus_database_name": corpus,
        "product_database_name": "", "product_object_root": "", "artifact_root": str(tmp_path / "artifacts"),
        "settings_file": str(tmp_path / "settings.json")})
    _sql(settings, "postgres", f'CREATE DATABASE "{corpus}"')
    restored: dict[str, str] = {}
    try:
        _sql(settings, corpus, "create table alembic_version (version_num text)", "insert into alembic_version values ('x')")
        backup.create(settings, tmp_path / "set", tools=TOOLS)
        restored = backup.restore(settings, tmp_path / "set", suffix=f"mm{uuid4().hex[:6]}", files_to=tmp_path / "back",
                                  tools=TOOLS)["databases"]
        where = f"WHERE conversation_id = '{conversation}'"
        (back,) = _sql(settings, restored["operational"], f"SELECT data FROM chat_pictures {where}")
        (sha,) = _sql(settings, restored["operational"], f"SELECT sha256 FROM chat_pictures {where}")
        assert verified(bytes(back), str(sha)).data == data  # type: ignore[call-overload]
        assert _sql(settings, restored["operational"], f"SELECT made_by FROM chat_pictures {where}") == [MADE_BY]
    finally:
        for name in (corpus, *restored.values()):
            _sql(settings, "postgres", f'DROP DATABASE IF EXISTS "{name}"')


@pytest.mark.parametrize("gone", ["chat_conversations", "projects"])
def test_a_made_picture_goes_with_its_conversation_and_its_project(engine: Engine, gone: str) -> None:
    _alembic("upgrade", HEAD)
    conversation = _conversation(engine)
    _made(engine, conversation)
    before = _count(engine, "chat_pictures")
    owner = "id" if gone == "chat_conversations" else "project_id"
    with engine.begin() as connection:
        connection.execute(text(f"DELETE FROM {gone} WHERE id = (SELECT {owner} FROM chat_conversations "
                                "WHERE id = CAST(:c AS uuid))"), {"c": conversation})
    assert _count(engine, "chat_pictures") == before - 1
