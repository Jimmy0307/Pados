# SPDX-License-Identifier: AGPL-3.0-only
"""Migration 20261223_0021: 0011 -> 0021 with existing corpus rows, and a downgrade that never drops an association.

Creates its own database next to the one PADOS_FC_MIGRATION_TEST_DATABASE names (loopback only) and drops it again.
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

BASE = os.environ.get("PADOS_FC_MIGRATION_TEST_DATABASE", "")
pytestmark = pytest.mark.skipif(not BASE, reason="set PADOS_FC_MIGRATION_TEST_DATABASE")
ROOT = Path(__file__).resolve().parents[2]
PREVIOUS, HEAD = "20260730_0011", "20261223_0021"


def _alembic(database: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, "PADOS_DB_NAME": database}, check=False)


@pytest.fixture
def database() -> Iterator[str]:
    settings = get_settings()
    if settings.db_host not in {"127.0.0.1", "localhost"} or not BASE.startswith("pados_fc_migration"):
        pytest.fail("migration test requires a dedicated loopback pados_fc_migration_* database")
    name = f"{BASE}_k21"
    admin = create_engine(lane_settings(settings, "postgres").database_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    done = _alembic(name, "upgrade", PREVIOUS)
    assert done.returncode == 0, done.stderr[-2000:]
    yield name
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def engine(database: str) -> Iterator[Engine]:
    built = create_engine(lane_settings(get_settings(), database).database_url)
    yield built
    built.dispose()


def _seed(engine: Engine) -> dict[str, str]:
    ids = {name: str(uuid4()) for name in ("a", "b", "doc", "doc2", "orphan", "odd", "v1", "v2", "v3", "v4", "rel")}
    with engine.begin() as connection:
        for key, classification in (("a", "internal"), ("b", "something-else")):
            connection.execute(text("INSERT INTO projects(id, name, root_path, classification) "
                                    "VALUES (CAST(:i AS uuid), :n, :n, :c)"),
                               {"i": ids[key], "n": f"p-{ids[key]}", "c": classification})
        for key, project in (("doc", ids["a"]), ("doc2", ids["a"]), ("orphan", None), ("odd", ids["b"])):
            connection.execute(text("INSERT INTO corpus_documents(id, canonical_title, project_id, status) "
                                    "VALUES (CAST(:i AS uuid), :t, CAST(:p AS uuid), 'PUBLISHED')"),
                               {"i": ids[key], "t": f"title {key}", "p": project})
        for key, document, path, day in (("v1", "doc", "sub/old.pdf", 1), ("v2", "doc", "sub\\new.pdf", 2),
                                         ("v3", "orphan", "x.pdf", 1), ("v4", "odd", "odd.pdf", 1)):
            connection.execute(text(
                "INSERT INTO corpus_document_versions(id, document_id, content_hash, file_size, parser_version, "
                "source_path, created_at) VALUES (CAST(:i AS uuid), CAST(:d AS uuid), :h, 1, 'pypdf', :s, :c)"),
                {"i": ids[key], "d": ids[document], "h": f"hash-{key}", "s": path, "c": f"2026-08-0{day}"})
        connection.execute(text(
            "INSERT INTO corpus_document_relationships(id, left_document_id, right_document_id, relationship_type) "
            "VALUES (CAST(:i AS uuid), CAST(:l AS uuid), CAST(:r AS uuid), 'RELATED')"),
            {"i": ids["rel"], "l": ids["doc"], "r": ids["doc2"]})
    return ids


def _rows(engine: Engine, sql: str) -> list[tuple[object, ...]]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(sql))]


def test_upgrade_keeps_every_row_and_gives_each_owned_document_its_association(engine: Engine, database: str) -> None:
    ids = _seed(engine)
    done = _alembic(database, "upgrade", HEAD)
    assert done.returncode == 0, done.stderr[-2000:]
    assert _rows(engine, "SELECT count(*) FROM corpus_documents") == [(4,)]
    associations = {row[0]: row[1:] for row in _rows(
        engine, "SELECT document_id::text, project_id::text, title, classification, status "
                "FROM corpus_project_documents")}
    assert associations == {ids["doc"]: (ids["a"], "title doc", "INTERNAL", "ACTIVE"),
                            ids["doc2"]: (ids["a"], "title doc2", "INTERNAL", "ACTIVE"),
                            ids["odd"]: (ids["b"], "title odd", "RESTRICTED", "ACTIVE")}  # unknown: the strictest
    assert sorted(_rows(engine, "SELECT document_version_id::text, ordinal, file_name "
                                "FROM corpus_project_document_versions")) == sorted(
        [(ids["v1"], 1, "sub/old.pdf"), (ids["v2"], 2, "sub\\new.pdf"), (ids["v4"], 1, "odd.pdf")])
    assert _rows(engine, "SELECT status, origin FROM corpus_project_relationships") == [("PROPOSED", "LEGACY")]


def test_an_untouched_upgrade_can_go_back_and_forward(engine: Engine, database: str) -> None:
    _seed(engine)
    assert _alembic(database, "upgrade", HEAD).returncode == 0
    before = _rows(engine, "SELECT id::text, project_id::text FROM corpus_documents ORDER BY 1")
    down = _alembic(database, "downgrade", PREVIOUS)
    assert down.returncode == 0, down.stderr[-2000:]
    assert _rows(engine, "SELECT id::text, project_id::text FROM corpus_documents ORDER BY 1") == before
    assert _rows(engine, "SELECT to_regclass('corpus_project_documents')") == [(None,)]
    assert _alembic(database, "upgrade", HEAD).returncode == 0
    assert _rows(engine, "SELECT count(*) FROM corpus_project_documents") == [(3,)]


@pytest.mark.parametrize("change", [
    "INSERT INTO corpus_project_documents(id, project_id, document_id, title, classification, created_by, updated_by) "
    "SELECT gen_random_uuid(), CAST(:b AS uuid), CAST(:doc AS uuid), 't', 'INTERNAL', 'x', 'x'",
    "UPDATE corpus_project_documents SET notes = 'mine', updated_by = 'someone' WHERE document_id = CAST(:doc AS uuid) "
    "AND CAST(:b AS uuid) IS NOT NULL",
    "DELETE FROM corpus_project_documents WHERE document_id = CAST(:doc AS uuid) AND CAST(:b AS uuid) IS NOT NULL",
])
def test_a_downgrade_that_would_lose_project_knowledge_is_refused(engine: Engine, database: str, change: str) -> None:
    ids = _seed(engine)
    assert _alembic(database, "upgrade", HEAD).returncode == 0
    with engine.begin() as connection:
        connection.execute(text(change), {"b": ids["b"], "doc": ids["doc"]})
    before = _rows(engine, "SELECT count(*) FROM corpus_project_documents")
    down = _alembic(database, "downgrade", PREVIOUS)
    assert down.returncode != 0 and "KNOWLEDGE_DOWNGRADE_REFUSED" in down.stderr
    assert _rows(engine, "SELECT version_num FROM alembic_version") == [(HEAD,)]
    assert _rows(engine, "SELECT count(*) FROM corpus_project_documents") == before


def test_purge_tombstones_cannot_be_changed_or_removed(engine: Engine, database: str) -> None:
    assert _alembic(database, "upgrade", HEAD).returncode == 0
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO corpus_purge_tombstones(id, content_hash, versions, pages, chunks, evidence_spans, reason, "
            "purged_by) VALUES (gen_random_uuid(), 'h', 1, 1, 1, 1, 'r', 'x')"))
    for statement in ("DELETE FROM corpus_purge_tombstones", "UPDATE corpus_purge_tombstones SET reason = 'other'"):
        with pytest.raises(DBAPIError, match="CORPUS_TOMBSTONE_APPEND_ONLY"), engine.begin() as connection:
            connection.execute(text(statement))
