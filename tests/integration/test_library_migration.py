# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the engine fixture is imported by name
"""Migrations 20261224_library_corpus and 20261224_library_memory: additive, and a downgrade that never drops a choice.

Creates its own databases next to the one PADOS_FC_MIGRATION_TEST_DATABASE names (loopback only) and drops them again.
"""
from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine, text

from pados.config import get_settings, lane_settings
from tests.integration.test_knowledge_migration_0021 import BASE, _alembic, _rows, _seed

pytestmark = pytest.mark.skipif(not BASE, reason="set PADOS_FC_MIGRATION_TEST_DATABASE")
CORPUS, OPERATIONAL = ("20261223_0021", "20261224_library_corpus"), ("20261224_0027_schedules", "20261224_library_memory")


@pytest.fixture
def database() -> Iterator[str]:
    settings = get_settings()
    if settings.db_host not in {"127.0.0.1", "localhost"} or not BASE.startswith("pados_fc_migration"):
        pytest.fail("migration test requires a dedicated loopback pados_fc_migration_* database")
    name = f"{BASE}_lib"
    admin = create_engine(lane_settings(settings, "postgres").database_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    yield name
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def engine(database: str) -> Iterator[Engine]:
    built = create_engine(lane_settings(get_settings(), database).database_url)
    yield built
    built.dispose()


def _to(database: str, direction: str, revision: str) -> None:
    done = _alembic(database, direction, revision)
    assert done.returncode == 0, done.stderr[-2000:]


def _corpus_with_rows(engine: Engine, database: str) -> dict[str, str]:
    """The rows of ``_seed`` belong to the oldest corpus schema, so that they pass both migrations."""
    _to(database, "upgrade", "20260730_0011")
    ids = _seed(engine)
    _to(database, "upgrade", CORPUS[0])
    return ids


ASSOCIATIONS = "SELECT id::text, title, classification, status FROM corpus_project_documents ORDER BY 1"


def test_the_corpus_goes_forward_and_back_without_touching_a_document(engine: Engine, database: str) -> None:
    _corpus_with_rows(engine, database)
    before = _rows(engine, ASSOCIATIONS)
    _to(database, "upgrade", CORPUS[1])
    assert len(before) == 3 and _rows(engine, ASSOCIATIONS) == before
    assert _rows(engine, "SELECT count(*) FROM corpus_project_knowledge_settings") == [(0,)]  # nobody keeps files
    _to(database, "downgrade", CORPUS[0])
    assert _rows(engine, ASSOCIATIONS) == before
    assert _rows(engine, "SELECT to_regclass('corpus_originals')") == [(None,)]
    _to(database, "upgrade", CORPUS[1])


@pytest.mark.parametrize("change", [
    "UPDATE corpus_project_documents SET review_on = '2027-01-01'",
    "INSERT INTO corpus_project_files(project_id, folder, path, project_document_id) "
    "SELECT project_id, 'Papers', id::text, id FROM corpus_project_documents",
    "INSERT INTO corpus_originals(content_hash, size_bytes, content) VALUES (repeat('a', 64), 1, 'x')",
    "INSERT INTO corpus_project_knowledge_settings(project_id, keep_originals, updated_by) "
    "SELECT DISTINCT project_id, true, 'someone' FROM corpus_project_documents",
])
def test_a_downgrade_that_would_lose_a_choice_is_refused(engine: Engine, database: str, change: str) -> None:
    _corpus_with_rows(engine, database)
    _to(database, "upgrade", CORPUS[1])
    with engine.begin() as connection:
        connection.execute(text(change))
    down = _alembic(database, "downgrade", CORPUS[0])
    assert down.returncode != 0 and "KNOWLEDGE_DOWNGRADE_REFUSED" in down.stderr
    assert _rows(engine, "SELECT version_num FROM alembic_version") == [(CORPUS[1],)]


def test_the_memory_vectors_are_a_cache_that_can_go(engine: Engine, database: str) -> None:
    _to(database, "upgrade", OPERATIONAL[1])
    assert _rows(engine, "SELECT count(*) FROM memory_text_embeddings") == [(0,)]
    _to(database, "downgrade", OPERATIONAL[0])
    assert _rows(engine, "SELECT to_regclass('memory_text_embeddings')") == [(None,)]
    _to(database, "upgrade", OPERATIONAL[1])
