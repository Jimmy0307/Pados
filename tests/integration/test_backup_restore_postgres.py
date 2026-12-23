# SPDX-License-Identifier: AGPL-3.0-only
"""A backup set round trip against a real PostgreSQL server, and the refusals that protect existing data."""
from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from pados.config import Settings, lane_settings
from pados.install import backup
from pados.install.backup import BackupError, Tools

pytestmark = pytest.mark.skipif(not os.environ.get("PADOS_FC_MIGRATION_TEST_DATABASE"),
                                reason="set PADOS_FC_MIGRATION_TEST_DATABASE (a disposable loopback server)")
TOOLS = Tools(os.environ.get("PADOS_PG_BIN"))


def _sql(settings: Settings, database: str, *statements: str) -> list[object]:
    engine = create_engine(lane_settings(settings, database).database_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            result = [connection.execute(text(item)) for item in statements][-1]
            return list(result.scalars()) if result.returns_rows else []
    finally:
        engine.dispose()


@pytest.fixture
def installation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    base, mark = Settings(), uuid4().hex[:8]
    names = {"operational_database_name": f"bk_op_{mark}", "corpus_database_name": f"bk_co_{mark}"}
    store = tmp_path / "artifacts"
    (store / "ab").mkdir(parents=True)
    (store / "ab" / "evidence.json").write_text('{"kept": true}', encoding="utf-8")
    monkeypatch.setenv("PADOS_CORPUS_RUNTIME_ARTIFACT_ROOT", str(tmp_path / "absent"))
    settings = base.model_copy(update={**names, "artifact_root": str(store), "product_database_name": "",
                                       "db_name": names["operational_database_name"],
                                       "product_object_root": ""})
    for number, name in enumerate(names.values()):
        _sql(settings, "postgres", f'CREATE DATABASE "{name}"')
        _sql(settings, name, "create table alembic_version (version_num text)",
             f"insert into alembic_version values ('rev{number}')", "create table notes (body text)",
             f"insert into notes values ('memory {number}')",
             # The line that is dropped for older servers, but as content: a script keeps its line breaks as they are.
             "comment on table notes is E'a\\nSET transaction_timeout = 0;\\nb'")
    try:
        yield settings
    finally:
        for name in _sql(settings, "postgres", f"select datname from pg_database where datname like 'bk\\___\\_{mark}%'"):
            _sql(settings, "postgres", f'DROP DATABASE "{name}"')


def test_a_set_round_trips_into_new_databases_and_a_new_directory(installation: Settings, tmp_path: Path) -> None:
    created = backup.create(installation, tmp_path / "set", tools=TOOLS)
    assert (created["databases"], created["files"]) == (["operational", "corpus"], 1)
    assert created["left_out"]["missing_stores"] == ["corpus-objects"]
    _sql(installation, installation.operational_database_name, "delete from notes")  # the original changes afterwards
    restored = backup.restore(installation, tmp_path / "set", suffix="r1", files_to=tmp_path / "back", tools=TOOLS)
    assert _sql(installation, restored["databases"]["operational"], "select body from notes") == ["memory 0"]
    assert _sql(installation, restored["databases"]["corpus"], "select body from notes") == ["memory 1"]
    assert _sql(installation, restored["databases"]["corpus"], "select obj_description('notes'::regclass)") == [
        "a\nSET transaction_timeout = 0;\nb"]
    assert _sql(installation, installation.operational_database_name, "select body from notes") == []
    assert (tmp_path / "back" / "artifacts" / "ab" / "evidence.json").read_text(encoding="utf-8") == '{"kept": true}'
    with pytest.raises(BackupError, match="^RESTORE_DATABASE_EXISTS$"):
        backup.restore(installation, tmp_path / "set", suffix="r1", files_to=tmp_path / "again", tools=TOOLS)
    with pytest.raises(BackupError, match="^RESTORE_DIRECTORY_EXISTS$"):
        backup.restore(installation, tmp_path / "set", suffix="r2", files_to=tmp_path / "back", tools=TOOLS)
    with pytest.raises(BackupError, match="^BACKUP_DESTINATION_EXISTS$"):
        backup.create(installation, tmp_path / "set", tools=TOOLS)
    with pytest.raises(BackupError, match="^BACKUP_INSIDE_A_STORE$"):
        backup.create(installation, tmp_path / "artifacts" / "set", tools=TOOLS)


def test_a_changed_incomplete_or_extended_set_is_refused(installation: Settings, tmp_path: Path) -> None:
    backup.create(installation, tmp_path / "set", tools=TOOLS)
    changes = {"changed": lambda root: (root / "corpus.dump").write_bytes(b"other"),
               "missing": lambda root: (root / "corpus.dump").unlink(),
               "extended": lambda root: (root / "extra.txt").write_text("x", encoding="utf-8")}
    for name, change in changes.items():
        copy = tmp_path / name
        shutil.copytree(tmp_path / "set", copy)
        change(copy)
        with pytest.raises(BackupError, match="^BACKUP_CONTENT_MISMATCH$"):
            backup.restore(installation, copy, suffix=name, files_to=tmp_path / f"{name}-files", tools=TOOLS)
        assert not (tmp_path / f"{name}-files").exists()
    (tmp_path / "set" / backup.MANIFEST).unlink()  # what an interrupted backup leaves
    with pytest.raises(BackupError, match="^BACKUP_MANIFEST_INVALID$"):
        backup.verify(tmp_path / "set")


def test_a_missing_psql_is_reported_before_anything_is_created(installation: Settings, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    backup.create(installation, tmp_path / "set", tools=TOOLS)
    monkeypatch.setattr(backup, "_server_version", lambda *_: 160000)
    (tmp_path / "empty").mkdir()
    with pytest.raises(BackupError, match="^POSTGRES_CLIENT_TOOLS_NOT_FOUND$"):
        backup.restore(installation, tmp_path / "set", suffix="r1", files_to=tmp_path / "back",
                       tools=Tools(str(tmp_path / "empty")))
    name = f"{installation.operational_database_name}_r1"
    assert _sql(installation, "postgres", f"select datname from pg_database where datname = '{name}'") == []
