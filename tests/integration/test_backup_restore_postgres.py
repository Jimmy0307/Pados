# SPDX-License-Identifier: AGPL-3.0-only
"""A backup set round trip against a real PostgreSQL server, and the refusals that protect existing data."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from pados.config import Settings, lane_settings
from pados.install import backup, backup_cli, backup_crypto, backup_encrypted, backup_targets
from pados.install.backup import BackupError, Tools
from pados.install.backup_crypto import KdfCost
from pados.owner_settings import SCHEMA, stored_values
from tests.integration.test_knowledge_migration_0021 import _alembic

# Characters that are ordinary in a Linux file name must not make a finished backup impossible to restore.
EVIDENCE = "evidence.json" if os.name == "nt" else "evidence 10:30 a\\\\b.json"
SAVED = json.dumps({"schema": SCHEMA, "revision": 1, "values": {"PADOS_LOG_LEVEL": "DEBUG"}, "history": []})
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
    (store / "ab" / EVIDENCE).write_text('{"kept": true}', encoding="utf-8")
    (tmp_path / "settings.json").write_text(SAVED, encoding="utf-8")
    monkeypatch.setenv("PADOS_CORPUS_RUNTIME_ARTIFACT_ROOT", str(tmp_path / "absent"))
    settings = base.model_copy(update={**names, "artifact_root": str(store), "product_database_name": "",
                                       "db_name": names["operational_database_name"],
                                       "product_object_root": "", "settings_file": str(tmp_path / "settings.json")})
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
    assert (created["databases"], created["files"]) == (["operational", "corpus"], 2)
    assert created["left_out"]["missing_stores"] == ["corpus-objects"]
    _sql(installation, installation.operational_database_name, "delete from notes")  # the original changes afterwards
    restored = backup.restore(installation, tmp_path / "set", suffix="r1", files_to=tmp_path / "back", tools=TOOLS)
    assert _sql(installation, restored["databases"]["operational"], "select body from notes") == ["memory 0"]
    assert _sql(installation, restored["databases"]["corpus"], "select body from notes") == ["memory 1"]
    assert _sql(installation, restored["databases"]["corpus"], "select obj_description('notes'::regclass)") == [
        "a\nSET transaction_timeout = 0;\nb"]
    assert _sql(installation, installation.operational_database_name, "select body from notes") == []
    assert (tmp_path / "back" / "artifacts" / "ab" / EVIDENCE).read_text(encoding="utf-8") == '{"kept": true}'
    assert stored_values(tmp_path / "back" / "owner-settings" / "settings.json") == {"PADOS_LOG_LEVEL": "DEBUG"}
    with pytest.raises(BackupError, match="^RESTORE_DATABASE_EXISTS$"):
        backup.restore(installation, tmp_path / "set", suffix="r1", files_to=tmp_path / "again", tools=TOOLS)
    with pytest.raises(BackupError, match="^RESTORE_DIRECTORY_EXISTS$"):
        backup.restore(installation, tmp_path / "set", suffix="r2", files_to=tmp_path / "back", tools=TOOLS)
    with pytest.raises(BackupError, match="^BACKUP_DESTINATION_EXISTS$"):
        backup.create(installation, tmp_path / "set", tools=TOOLS)
    with pytest.raises(BackupError, match="^BACKUP_INSIDE_A_STORE$"):
        backup.create(installation, tmp_path / "artifacts" / "set", tools=TOOLS)


def test_a_set_round_trips_in_folders_that_the_code_page_cannot_name(installation: Settings, tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """No code page of Windows has Thai and Korean letters. The first restore takes the way of this server, the second one
    always the script of a server before 17."""
    folder = tmp_path / "ไทย 한글"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    backup.create(installation, folder / "set", tools=TOOLS)
    for suffix, since in (("u1", backup_targets._TRANSACTION_TIMEOUT_SINCE), ("u2", 10**9)):
        monkeypatch.setattr(backup_targets, "_TRANSACTION_TIMEOUT_SINCE", since)
        restored = backup.restore(installation, folder / "set", suffix=suffix, files_to=folder / suffix, tools=TOOLS)
        assert _sql(installation, restored["databases"]["operational"], "select body from notes") == ["memory 0"]


def test_kept_original_files_come_back_byte_for_byte(installation: Settings, tmp_path: Path) -> None:
    name = installation.corpus_database_name
    _sql(installation, name, "drop table alembic_version")
    done = _alembic(name, "upgrade", "20261224_0022_library")
    assert done.returncode == 0, done.stderr[-2000:]
    content = bytes(range(256)) * 3
    digest = hashlib.sha256(content).hexdigest()
    _sql(installation, name, "INSERT INTO corpus_originals(content_hash, size_bytes, content) VALUES "
                             f"('{digest}', {len(content)}, decode('{content.hex()}', 'hex'))")
    backup.create(installation, tmp_path / "set", tools=TOOLS)
    _sql(installation, name, "DELETE FROM corpus_originals")
    restored = backup.restore(installation, tmp_path / "set", suffix="o1", files_to=tmp_path / "back", tools=TOOLS)
    assert _sql(installation, restored["databases"]["corpus"],
                "SELECT encode(sha256(content), 'hex') FROM corpus_originals WHERE content_hash = "
                f"'{digest}' AND size_bytes = octet_length(content)") == [digest]


@pytest.mark.parametrize("encrypted", [False, True])
def test_project_folders_come_back_and_the_restored_database_names_them(installation: Settings, tmp_path: Path,
                                                                        encrypted: bool) -> None:
    workspace, elsewhere = tmp_path / "workspace", tmp_path / "elsewhere"
    (workspace / "plan-1").mkdir(parents=True)
    (workspace / "plan-1" / "guide.md").write_text("mine", encoding="utf-8")
    settings = installation.model_copy(update={"product_workspace_root": str(workspace)})
    old = {"project": str(workspace / "plan-1"), "artifact": (tmp_path / "artifacts" / "ab" / EVIDENCE).as_posix()}
    _sql(settings, settings.operational_database_name, "create table projects (root_path text)",
         f"insert into projects values ($p${old['project']}$p$), ($p${workspace / 'empty'}$p$), ($p${elsewhere}$p$)",
         "create table worker_job_artifacts (path text)", f"insert into worker_job_artifacts values ($p${old['artifact']}$p$)")
    back, target = tmp_path / "back", tmp_path / "set"
    if encrypted:
        created = backup_encrypted.create(settings, target, OWNER, tools=TOOLS, cost=COST)
        restored = backup_encrypted.restore(settings, target, OWNER, suffix="p1", files_to=back, tools=TOOLS)
    else:
        created = backup.create(settings, target, tools=TOOLS)
        restored = backup.restore(settings, target, suffix="p1", files_to=back, tools=TOOLS)
    assert created["left_out"]["project_folders"] == [str(elsewhere)]
    name = restored["databases"]["operational"]
    assert set(_sql(settings, name, "select root_path from projects")) == {
        str(back / "projects" / "plan-1"), str(back / "projects" / "empty"), str(elsewhere)}
    assert (back / "projects" / "empty").is_dir()
    assert _sql(settings, name, "select path from worker_job_artifacts") == [(back / "artifacts" / "ab" / EVIDENCE).as_posix()]
    assert old["project"] in _sql(settings, settings.operational_database_name, "select root_path from projects")
    assert (back / "projects" / "plan-1" / "guide.md").read_text(encoding="utf-8") == "mine"
    assert restored["paths_updated"] == 3 and restored["settings"]["PADOS_PRODUCT_WORKSPACE_ROOT"] == str(back / "projects")


def test_project_folders_can_be_left_out_and_are_named(installation: Settings, tmp_path: Path) -> None:
    folder = tmp_path / "workspace" / "large"
    folder.mkdir(parents=True)
    (folder / "big.bin").write_bytes(b"x")
    settings = installation.model_copy(update={"product_workspace_root": str(tmp_path / "workspace"), "api_port": 1})
    _sql(settings, settings.operational_database_name, "create table projects (root_path text)",
         f"insert into projects values ($p${folder}$p$)")
    parser, restoring = argparse.ArgumentParser(), argparse.ArgumentParser()
    backup_cli.add_arguments(parser, restoring)
    args = parser.parse_args(["--to", str(tmp_path / "set"), "--without-projects", "--pg-bin", os.environ.get("PADOS_PG_BIN", "")])
    created = backup_cli.run_backup(args, lambda _: settings)
    assert created["left_out"]["project_folders"] == [str(folder)]
    assert not (tmp_path / "set" / "files" / "projects").exists()


def test_without_saved_settings_there_is_nothing_to_keep(installation: Settings, tmp_path: Path) -> None:
    (tmp_path / "settings.json").unlink()
    created = backup.create(installation, tmp_path / "set", tools=TOOLS)
    assert created["files"] == 1 and backup.verify(tmp_path / "set")["stores"] == ["artifacts"]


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
    monkeypatch.setattr(backup_targets, "server_version", lambda *_: 160000)
    (tmp_path / "empty").mkdir()
    with pytest.raises(BackupError, match="^POSTGRES_CLIENT_TOOLS_NOT_FOUND$"):
        backup.restore(installation, tmp_path / "set", suffix="r1", files_to=tmp_path / "back",
                       tools=Tools(str(tmp_path / "empty")))
    name = f"{installation.operational_database_name}_r1"
    assert _sql(installation, "postgres", f"select datname from pg_database where datname = '{name}'") == []


COST = KdfCost(19 * 1024, 1, 1)  # the smallest accepted cost: these tests are about the content
OWNER = backup_crypto.passphrase("correct horse battery")


def _made(settings: Settings, mark: str) -> list[object]:
    return _sql(settings, "postgres", f"select datname from pg_database where datname like '%\\_{mark}'")


def _files_with(root: Path, *needles: bytes) -> list[str]:
    return [path.name for path in root.rglob("*") if path.is_file() and any(item in path.read_bytes() for item in needles)]


@pytest.mark.parametrize("server", [None, 160000])
def test_an_encrypted_backup_round_trips_with_either_key(installation: Settings, tmp_path: Path, server: int | None,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    if server is not None:  # the path of servers before 17, which goes through a temporary script
        monkeypatch.setattr(backup_targets, "server_version", lambda *_: server)
    private = tmp_path / "temp"
    private.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(private))
    key, target = backup_crypto.new_recovery_key(), tmp_path / "out" / "set.padosbackup"
    created = backup_encrypted.create(installation, target, OWNER, recovery=backup_crypto.recovery_secret(key),
                                      tools=TOOLS, cost=COST)
    assert (created["databases"], created["files"], created["encrypted"]) == (["operational", "corpus"], 2, True)
    assert [path.name for path in target.parent.iterdir()] == ["set.padosbackup"]
    assert _files_with(target.parent, EVIDENCE.encode(), b"operational", b"alembic", b"memory 0", b"kept") == []
    for mark, secret in (("p1", OWNER), ("k1", backup_crypto.recovery_secret(key))):
        restored = backup_encrypted.restore(installation, target, secret, suffix=mark, files_to=tmp_path / mark, tools=TOOLS)
        assert _sql(installation, restored["databases"]["corpus"], "select body from notes") == ["memory 1"]
        assert _sql(installation, restored["databases"]["corpus"], "select obj_description('notes'::regclass)") == [
            "a\nSET transaction_timeout = 0;\nb"]
        assert (tmp_path / mark / "artifacts" / "ab" / EVIDENCE).read_text(encoding="utf-8") == '{"kept": true}'
        assert (tmp_path / mark / "owner-settings" / "settings.json").read_text(encoding="utf-8") == SAVED
        assert _sql(installation, "postgres", "select description from pg_shdescription where description like 'pados%'") == []
    assert list(private.iterdir()) == []


def test_a_refused_key_or_damage_creates_nothing(installation: Settings, tmp_path: Path) -> None:
    target = tmp_path / "set.padosbackup"
    backup_encrypted.create(installation, target, OWNER, tools=TOOLS, cost=COST)
    data = target.read_bytes()
    cases = {"BACKUP_KEY_REFUSED": (data, backup_crypto.passphrase("not the passphrase")),
             "BACKUP_DAMAGED_OR_INCOMPLETE": (data[:-1], OWNER)}
    for code, (content, secret) in cases.items():
        target.write_bytes(content)
        with pytest.raises(BackupError, match=f"^{code}$"):
            backup_encrypted.restore(installation, target, secret, suffix="no1", files_to=tmp_path / "back", tools=TOOLS)
    assert _made(installation, "no1") == [] and not (tmp_path / "back").exists()


def test_an_interrupted_backup_leaves_nothing_and_can_run_again(installation: Settings, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(*_: object) -> None:
        raise KeyboardInterrupt

    for module, target in ((backup_encrypted, tmp_path / "out" / "one"), (backup, tmp_path / "out" / "two")):
        with monkeypatch.context() as patch:
            patch.setattr(backup, "files_of", interrupted)
            with pytest.raises(KeyboardInterrupt):
                if module is backup:
                    backup.create(installation, target, tools=TOOLS)
                else:
                    backup_encrypted.create(installation, target, OWNER, tools=TOOLS, cost=COST)
        assert list((tmp_path / "out").iterdir()) == []
    backup_encrypted.create(installation, tmp_path / "out" / "one", OWNER, tools=TOOLS, cost=COST)
    assert len(backup_encrypted.verify(tmp_path / "out" / "one", OWNER)["databases"]) == 2


def test_an_interrupted_restore_takes_its_databases_and_files_away(installation: Settings, tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    target, original = tmp_path / "set.padosbackup", backup.restore_entry
    backup_encrypted.create(installation, target, OWNER, tools=TOOLS, cost=COST)

    def stops_at_the_files(*arguments: object) -> None:
        original(*arguments)  # type: ignore[arg-type]
        if "lane" not in arguments[3]:  # type: ignore[operator]
            assert len(_made(installation, "ir1")) == 2
            raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(backup, "restore_entry", stops_at_the_files)
        with pytest.raises(KeyboardInterrupt):
            backup_encrypted.restore(installation, target, OWNER, suffix="ir1", files_to=tmp_path / "back", tools=TOOLS)
    assert _made(installation, "ir1") == [] and not (tmp_path / "back").exists()
    backup_encrypted.restore(installation, target, OWNER, suffix="ir1", files_to=tmp_path / "back", tools=TOOLS)


def test_a_dump_program_that_fails_leaves_no_file(installation: Settings, tmp_path: Path) -> None:
    broken = installation.model_copy(update={"corpus_database_name": "bk_does_not_exist"})
    with pytest.raises(BackupError, match="^(PG_DUMP_FAILED|DATABASE_NOT_READABLE)$"):
        backup_encrypted.create(broken, tmp_path / "out" / "set", OWNER, tools=TOOLS, cost=COST)
    assert list((tmp_path / "out").iterdir()) == []
