# SPDX-License-Identifier: AGPL-3.0-only
"""An update of a filled database that an older PADOS made: backup, migration, the way back, and a restored copy put to
use. Real databases on the private PostgreSQL, so this runs where the component was built."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from pados.config import Settings, get_settings
from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.enterprise.key_store import DATABASE, InstallationSecrets
from pados.install import (
    activation,
    backup,
    backup_targets,
    config_edit,
    data_work,
    database,
    local_postgres,
    update_safety,
)
from pados.install.backup_errors import BackupError
from pados.install.home import config_file, ensure_layout
from pados.install.local_postgres import Cluster, Component
from tests.install.memory_keys import in_memory

BUILT = Path(__file__).resolve().parents[2] / "packages" / "installer" / "build" / "postgres"
pytestmark = pytest.mark.skipif(os.name != "nt" or not (BUILT / "component.json").is_file(),
                                reason="the PostgreSQL component is not built")
OLD = {"PADOS_OPERATIONAL_REVISION": "20260808_0013", "PADOS_CORPUS_REVISION": "20260730_0011"}
KNOWN = "An older project"


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Cluster, InstallationSecrets, int]]:
    home = tmp_path_factory.mktemp("update")
    ensure_layout(home)
    cluster, store = Cluster(home, Component(BUILT)), in_memory(home)
    cluster.create(store, local_postgres.free_port())
    yield cluster, store, cluster.start(0)
    cluster.stop()


@pytest.fixture
def old(server: tuple[Cluster, InstallationSecrets, int], request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    """A filled installation at older revisions, whose proof database does not have a schema yet."""
    cluster, store, port = server
    name = f"pados_t{abs(hash(request.node.name)) % 10**8}"
    values = {"PADOS_HOME": str(cluster.home), "PADOS_CONFIG_FILE": str(config_file(cluster.home)), "PADOS_DB_HOST": "127.0.0.1",
              "PADOS_DB_PORT": str(port), "PADOS_DB_USER": "pados", "PADOS_DB_PASSWORD": store.get(DATABASE) or "",
              "PADOS_DB_NAME": name, "PADOS_OPERATIONAL_DATABASE_NAME": name, "PADOS_CORPUS_DATABASE_NAME": f"{name}_corpus",
              "PADOS_PRODUCT_DATABASE_NAME": f"{name}_proof", "PADOS_ARTIFACT_ROOT": str(cluster.home / "data" / "artifacts"),
              "PADOS_PRODUCT_WORKSPACE_ROOT": "", "PADOS_PRODUCT_OBJECT_ROOT": "", "PADOS_API_PORT": str(local_postgres.free_port()),
              local_postgres.COMPONENT_VARIABLE: str(BUILT), "PADOS_DB_MANAGED": "true"}
    for key, value in {**values, **OLD}.items():
        monkeypatch.setenv(key, value)
    hidden = {"PADOS_DB_PASSWORD"}
    config_file(cluster.home).write_text("".join(f"{key}={value}\n" for key, value in values.items() if key not in hidden),
                                         encoding="utf-8")
    get_settings.cache_clear()
    settings = get_settings()
    database.create_missing_databases(settings)
    monkeypatch.setattr(database, "managed_lanes", lambda s, real=database.managed_lanes: real(s)[:2])
    assert database.upgrade(settings)["status"] == "CURRENT"
    monkeypatch.undo()
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    backup_targets.query(settings, name, "INSERT INTO projects (name, root_path, default_branch, status, classification) "
                         f"VALUES ('{KNOWN}', 'C:/work/old', 'main', 'active', 'internal')")
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


def _names(settings: Settings, name: str | None = None) -> list[str]:
    return list(backup_targets.query(settings, name or settings.operational_database_name, "SELECT name FROM projects ORDER BY name"))


def _states(settings: Settings) -> list[str]:
    return [lane["state"] for lane in database.check(settings)["lanes"]]


def test_an_older_filled_database_is_saved_migrated_and_taken_back(old: Settings) -> None:
    home = Path(os.environ["PADOS_HOME"])
    before = _states(old)
    assert before == ["UPGRADE_AVAILABLE", "UPGRADE_AVAILABLE", "UNINITIALIZED"]
    saved = update_safety.save(old, home, "0.1.0-alpha.1")
    assert saved["lanes"] == ["corpus", "operational"]
    manifest = backup.verify(Path(saved["path"]))
    assert [item["revision"] for item in manifest["databases"]] == [[value] for value in OLD.values()]
    assert database.upgrade(old)["status"] == "CURRENT"
    assert _names(old) == [KNOWN]
    backup_targets.query(old, old.operational_database_name, "UPDATE projects SET name = 'Damaged by the update'")

    undone = update_safety.undo(old, home, Path(saved["path"]))

    assert _states(old) == before and _names(old) == [KNOWN]
    assert _names(old, undone["kept_aside"]["operational"]) == ["Damaged by the update"]
    assert list((home / "cache").glob("undo-*")) == []
    assert database.upgrade(old)["status"] == "CURRENT"  # and the next try works


def test_a_way_back_that_fails_halfway_changes_nothing(old: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Path(os.environ["PADOS_HOME"])
    saved = update_safety.save(old, home, "x/../y")
    assert Path(saved["path"]).parent == home / "backups"
    assert database.upgrade(old)["status"] == "CURRENT"
    real, calls = update_safety._rename, []

    def breaks(settings: Settings, a: str, b: str) -> None:
        calls.append((a, b))
        if len(calls) == 4:
            raise BackupError("DATABASE_NOT_RENAMED")
        real(settings, a, b)

    monkeypatch.setattr(update_safety, "_rename", breaks)
    with pytest.raises(BackupError, match="DATABASE_NOT_RENAMED"):
        update_safety.undo(old, home, Path(saved["path"]))
    assert _states(old) == ["CURRENT"] * 3 and _names(old) == [KNOWN]


KILLED = """
import os, sys
from pathlib import Path
from pados.config import get_settings
from pados.install import backup, update_safety
point, source = sys.argv[1], Path(sys.argv[2])
real, done = update_safety._rename, []
def rename(settings, old, new):
    if len(done) == int(point):
        os._exit(9)
    real(settings, old, new)
    done.append(new)
if point == "copy":
    backup.restore_entry = lambda *a: os._exit(9)
else:
    update_safety._rename = rename
update_safety.undo(get_settings(), Path(os.environ["PADOS_HOME"]), source)
"""


def _killed(point: str, saved: Path) -> None:
    assert subprocess.run([sys.executable, "-c", KILLED, point, str(saved)], check=False).returncode == 9


def test_a_way_back_that_is_killed_anywhere_is_completed(old: Settings) -> None:
    home = Path(os.environ["PADOS_HOME"])
    before, saved = _states(old), Path(update_safety.save(old, home, "1")["path"])
    for point in ("copy", "0", "1", "2", "3", "4", "5"):
        assert database.upgrade(old)["status"] == "CURRENT"
        backup_targets.query(old, old.operational_database_name, "UPDATE projects SET name = 'Partly changed'")
        _killed(point, saved)
        assert update_safety.recover(old, home, saved)["status"] == "UNDONE"
        assert _states(old) == before and _names(old) == [KNOWN], point
        assert not (home / update_safety.EXCHANGE).exists() and not list((home / "cache").glob("undo-*"))
        assert not [name for name in update_safety._names(old) if name.startswith(old.db_name) and "_undo" in name]
    assert update_safety.recover(old, home, None)["status"] == "NOTHING_TO_RECOVER"


def test_a_database_of_a_person_with_such_a_name_is_never_dropped(old: Settings) -> None:
    """`pados restore --suffix undo20261227010000` is allowed: only the record of an undo says what that undo made."""
    home = Path(os.environ["PADOS_HOME"])
    saved = Path(update_safety.save(old, home, "1")["path"])
    result = backup.restore(old, saved, suffix="undo20261227010000", files_to=home / "data" / f"mine-{old.db_name}")
    mine = str(result["databases"]["operational"])
    notes = home / "cache" / "undo-notes" / "only-copy.txt"
    notes.parent.mkdir(parents=True)
    notes.write_text("mine", encoding="utf-8")
    engine = create_engine(old.model_copy(update={"db_name": mine}).database_url)
    with engine.connect() as connection:
        assert update_safety.recover(old, home, None) == {"status": "NOTHING_TO_RECOVER"}
        _killed("copy", saved)  # and an undo that was killed takes only its own copies with it
        assert update_safety.recover(old, home, saved)["status"] == "UNDONE"
        assert connection.exec_driver_sql("SELECT name FROM projects").scalars().all() == [KNOWN]
    engine.dispose()
    assert notes.read_text(encoding="utf-8") == "mine"
    ours = {name for name in update_safety._names(old) if name.startswith(old.db_name) and "_undo" in name}
    assert ours == set(result["databases"].values())
    assert update_safety.undo_copies(old, home) == {"databases": sorted(ours), "folders": [str(notes.parent)]}
    assert not (home / update_safety.UNDO).exists()


def test_the_number_is_written_before_the_first_copy_and_every_copy_carries_it(old: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Path(os.environ["PADOS_HOME"])
    saved = Path(update_safety.save(old, home, "1")["path"])
    monkeypatch.setattr(update_safety, "_stamp", lambda: "20261227020000")
    taken = backup_targets.restored_name(old.corpus_database_name, "undo20261227020000")
    backup_targets.query(old, "postgres", f'CREATE DATABASE "{taken}"')
    with pytest.raises(BackupError, match="RESTORE_DATABASE_EXISTS"):
        update_safety.undo(old, home, saved)
    update_safety.recover(old, home, None)
    assert taken in update_safety._names(old) and not (home / update_safety.UNDO).exists()
    seen: list[str] = []

    def stops(*_: object, **__: object) -> None:
        numbers = json.loads((home / update_safety.UNDO).read_text(encoding="utf-8"))["undos"]
        marks = backup_targets.commented(old, f"{update_safety._COPY_OF}%")
        seen.extend(name for name, comment in marks.items() if comment == f"{update_safety._COPY_OF}{numbers[0]}" and name.startswith(old.db_name))
        assert len(numbers) == 1
        raise BackupError("STOPPED")

    backup_targets.query(old, "postgres", f'DROP DATABASE "{taken}"')
    monkeypatch.setattr(update_safety, "_exchange", stops)
    with pytest.raises(BackupError, match="STOPPED"):
        update_safety.undo(old, home, saved)
    assert sorted(seen) == sorted(f"{lane.database}_undo20261227020000" for lane in database.managed_lanes(old))
    assert update_safety.undo_copies(old, home)["databases"] == []  # provable ones are not a riddle for the person
    update_safety.recover(old, home, None)
    assert _copies(old) == [] and not (home / update_safety.UNDO).exists()


def test_a_copy_that_was_put_to_use_is_not_dropped_when_it_is_set_aside(old: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ended after the exchange and before the end of the undo: the databases in use still carry its number."""
    home = Path(os.environ["PADOS_HOME"])
    saved = Path(update_safety.save(old, home, "1")["path"])

    def ended(*_: object) -> None:
        raise SystemExit(9)

    with monkeypatch.context() as patched:
        patched.setattr(update_safety, "_unmark", ended)
        with pytest.raises(SystemExit):
            update_safety.undo(old, home, saved)
    backup_targets.query(old, old.operational_database_name, "UPDATE projects SET name = 'Work after it'")
    monkeypatch.setattr(update_safety, "_unmark", lambda _settings: None)
    kept = update_safety.undo(old, home, saved)["kept_aside"]
    assert update_safety.recover(old, home, None) == {"status": "NOTHING_TO_RECOVER"}
    assert _names(old, kept["operational"]) == ["Work after it"] and _names(old) == [KNOWN]


def test_a_damaged_record_drops_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ensure_layout(tmp_path)
    monkeypatch.setattr(backup_targets, "query", lambda *_, **__: pytest.fail("nothing may be asked or dropped"))
    for text in ("{", "[]", '{"schema": "x"}', json.dumps({"schema": update_safety.UNDO_SCHEMA, "undos": ["../data"]}),
                 json.dumps({"schema": "pados.install.undo.v1", "databases": ["pados_undo20261227010000"], "folders": ["undo-20261227010000"]})):
        (tmp_path / update_safety.UNDO).write_text(text, encoding="utf-8")
        update_safety._drop_leftovers(Settings(_env_file=None), tmp_path)
        assert (tmp_path / update_safety.UNDO).exists()


def _copies(settings: Settings) -> list[str]:
    return sorted(name for name in update_safety._names(settings) if name.startswith(settings.db_name) and "_undo" in name)


def test_a_folder_that_was_there_before_is_never_taken_for_the_one_of_an_undo(old: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Path(os.environ["PADOS_HOME"])
    saved = Path(update_safety.save(old, home, "1")["path"])
    monkeypatch.setattr(update_safety, "_stamp", lambda: "20261227030000")
    mine = home / "cache" / "undo-20261227030000" / "only-copy.txt"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine", encoding="utf-8")
    try:
        with pytest.raises(BackupError, match="RESTORE_DIRECTORY_EXISTS"):
            update_safety.undo(old, home, saved)
        update_safety.recover(old, home, None)
        assert mine.read_text(encoding="utf-8") == "mine" and _copies(old) == []
    finally:
        shutil.rmtree(mine.parent, ignore_errors=True)


def test_two_installations_on_one_server_never_drop_the_copies_of_each_other(old: Settings, tmp_path: Path,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """Both take an update back in the same second, and both saw the names free before either one made its databases."""
    home, other = Path(os.environ["PADOS_HOME"]), tmp_path / "other"
    ensure_layout(other)
    saved = Path(update_safety.save(old, home, "1")["path"])
    monkeypatch.setattr(update_safety, "_stamp", lambda: "20261227040000")

    def stops(*_: object, **__: object) -> None:
        raise BackupError("STOPPED")

    with monkeypatch.context() as patched:  # the first one has made everything and is ended before it renames
        patched.setattr(update_safety, "_exchange", stops)
        with pytest.raises(BackupError, match="STOPPED"):
            update_safety.undo(old, home, saved)
    first = _copies(old)
    assert len(first) == 3
    with monkeypatch.context() as patched:
        patched.setattr(update_safety, "_names", lambda _settings: set())
        patched.setattr(backup_targets, "present_names", lambda _settings: set(), raising=False)
        with pytest.raises(BackupError, match="RESTORE_DATABASE"):
            update_safety.undo(old, other, saved)
    assert update_safety.recover(old, other, None) == {"status": "NOTHING_TO_RECOVER"}
    assert _copies(old) == first
    update_safety.recover(old, home, None)  # and the one that made them takes them away
    assert _copies(old) == []


def test_a_record_of_names_alone_permits_nothing(old: Settings) -> None:
    """The first form of the record named what an undo meant to make, also when somebody else had made it."""
    home = Path(os.environ["PADOS_HOME"])
    name = f"{old.operational_database_name}_undo20261227050000"
    backup_targets.query(old, "postgres", f'CREATE DATABASE "{name}"')
    folder = home / "cache" / "undo-20261227050000"
    folder.mkdir(parents=True)
    record = {"schema": "pados.install.undo.v1", "databases": [name], "folders": [folder.name]}
    (home / update_safety.UNDO).write_text(json.dumps(record), encoding="utf-8")
    try:
        assert update_safety.recover(old, home, None) == {"status": "NOTHING_TO_RECOVER"}
        assert name in update_safety._names(old) and folder.is_dir()
        assert update_safety.undo_copies(old, home) == {"databases": [name], "folders": sorted({str(folder), *update_safety.undo_folders(home)})}
        assert str(folder) in update_safety.undo_folders(home)
    finally:
        folder.rmdir()
        backup_targets.query(old, "postgres", f'DROP DATABASE "{name}"')


def test_an_undo_gives_postgresql_only_checked_bytes(old: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dump is SQL with the rights of the database account: another program can exchange it after the first check."""
    home = Path(os.environ["PADOS_HOME"])
    saved, real = Path(update_safety.save(old, home, "1")["path"]), backup.verify

    def exchanged(source: Path) -> dict[str, object]:
        manifest = real(source)
        (source / "operational.dump").write_bytes(b"other content")
        return manifest

    monkeypatch.setattr(backup, "verify", exchanged)
    monkeypatch.setattr(backup_targets, "load", lambda _client, _settings, _name, dump: pytest.fail(f"it got {b''.join(dump)!r}"))
    manifest_first = [item["lane"] for item in json.loads((saved / backup.MANIFEST).read_text(encoding="utf-8"))["databases"]]
    assert manifest_first[0] == "operational"
    with pytest.raises(BackupError, match="BACKUP_CONTENT_MISMATCH"):
        update_safety.undo(old, home, saved)
    assert _names(old) == [KNOWN]


def test_a_vacuum_of_the_server_does_not_stop_a_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """`WITH (FORCE)` is refused then ("permission denied to terminate process"); a plain DROP ends the vacuum itself."""
    asked: list[str] = []

    def query(_settings: Settings, _database: str, statement: str, **_: str) -> list[str]:
        asked.append(statement)
        if "FORCE" in statement:
            raise BackupError("DATABASE_NOT_READABLE")
        return []

    monkeypatch.setattr(backup_targets, "query", query)
    backup_targets.drop(Settings(_env_file=None), "a_undo1")
    assert [statement.endswith("(FORCE)") for statement in asked] == [True, False]


def test_a_missing_database_in_an_exchange_is_an_error_and_never_made_up(old: Settings) -> None:
    home = Path(os.environ["PADOS_HOME"])
    record = {"schema": update_safety.EXCHANGE_SCHEMA, "backup": "x", "steps": [["pados_gone", "pados_gone_later1"]]}
    (home / update_safety.EXCHANGE).write_text(json.dumps(record), encoding="utf-8")
    try:
        with pytest.raises(BackupError, match="EXCHANGE_NOT_COMPLETED"):
            update_safety.recover(old, home, None)
    finally:
        (home / update_safety.EXCHANGE).unlink()


def test_a_migration_whose_command_was_killed_is_ended_before_anything_else(old: Settings) -> None:
    home = Path(os.environ["PADOS_HOME"])
    saved = Path(update_safety.save(old, home, "1")["path"])
    engine = create_engine(old.database_url)
    blocker = engine.connect()  # the migration waits for this table until its command was killed
    blocker.exec_driver_sql("LOCK TABLE projects IN ACCESS EXCLUSIVE MODE")
    command = subprocess.Popen([sys.executable, "-m", "pados.install", "migrate"], stdout=subprocess.DEVNULL)
    lock = home / "state" / "migration"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not _taken(lock):
        time.sleep(0.05)
    time.sleep(3)
    command.kill()
    command.wait()
    assert _taken(lock)  # Alembic goes on without it
    with data_work.changing(home):
        data_work.settle(old, [old.operational_database_name, old.corpus_database_name, old.product_database_name])
    assert not _taken(lock)
    blocker.invalidate()  # settle ended it, too
    engine.dispose()
    update_safety.recover(old, home, saved)
    assert _names(old) == [KNOWN] and _states(old) == ["UPGRADE_AVAILABLE", "UPGRADE_AVAILABLE", "UNINITIALIZED"]


def _taken(lock: Path) -> bool:
    try:
        with store_lock(lock, timeout=0.0):
            return False
    except StoreLockTimeout:
        return True


def test_two_commands_do_not_change_the_databases_together(tmp_path: Path) -> None:
    ensure_layout(tmp_path)
    with data_work.changing(tmp_path), pytest.raises(BackupError, match="DATABASE_WORK_RUNS"), data_work.changing(tmp_path, wait=0.1):
        pass


def test_a_changed_or_foreign_backup_is_refused(old: Settings) -> None:
    home = Path(os.environ["PADOS_HOME"])
    saved = Path(update_safety.save(old, home, "1")["path"])
    other = old.model_copy(update={"operational_database_name": "pados_other"})
    with pytest.raises(BackupError, match="BACKUP_OF_OTHER_DATABASES"):
        update_safety.undo(other, home, saved)
    with (saved / "operational.dump").open("ab") as dump:
        dump.write(b"x")
    with pytest.raises(BackupError, match="BACKUP_CONTENT_MISMATCH"):
        update_safety.undo(old, home, saved)
    assert _names(old) == [KNOWN]


def test_a_restored_copy_is_put_to_use_and_exchanged_back(old: Settings) -> None:
    home = Path(os.environ["PADOS_HOME"])
    saved = Path(update_safety.save(old, home, "1")["path"])
    suffix, folder = activation.default_targets(home)
    result = backup.restore(old, saved, suffix=suffix, files_to=folder)
    databases = {**result["databases"]}
    assert activation.prepare(old.model_copy(update={"product_database_name": ""}), databases) == "MIGRATED"
    assert _states(old) == ["UPGRADE_AVAILABLE", "UPGRADE_AVAILABLE", "UNINITIALIZED"]  # the one in use is not migrated
    before = config_edit.read_config(config_file(home))
    assert update_safety.check(old, saved) == {"status": "SAME_DATABASES"}
    activation.activate(home, dict(result["settings"]))
    get_settings.cache_clear()
    copied = old.model_copy(update={"operational_database_name": databases["operational"], "corpus_database_name": databases["corpus"]})
    for step in (lambda: update_safety.check(copied, saved), lambda: update_safety.undo(copied, home, saved)):
        with pytest.raises(BackupError, match="BACKUP_OF_OTHER_DATABASES"):
            step()
    now = config_edit.read_config(config_file(home))
    assert now["PADOS_OPERATIONAL_DATABASE_NAME"] == databases["operational"] and _names(old, databases["operational"]) == [KNOWN]
    assert activation.switch_back(home)["status"] == "SWITCHED_BACK"
    assert config_edit.read_config(config_file(home)) == before
    activation.switch_back(home)  # and forward again
    assert config_edit.read_config(config_file(home)) == now


def test_a_database_that_is_not_in_the_backup_is_not_migrated(old: Settings) -> None:
    """The backup before an update leaves out a database without a schema. It stays the one in use, so nobody may change it."""
    saved = Path(update_safety.save(old, Path(os.environ["PADOS_HOME"]), "1")["path"])
    copies = backup.restore(old, saved, suffix="copy1", files_to=Path(os.environ["PADOS_HOME"]) / "data" / f"copy-{old.db_name}")["databases"]
    assert set(copies) == {"operational", "corpus"} and _states(old)[2] == "UNINITIALIZED"
    assert activation.prepare(old, copies) == "MIGRATED" + activation.OTHERS_PENDING
    assert _states(old) == ["UPGRADE_AVAILABLE", "UPGRADE_AVAILABLE", "UNINITIALIZED"]
    copy = activation._settings_of(old, copies)
    assert _states(copy) == ["CURRENT", "CURRENT", "UNINITIALIZED"]
    assert activation.prepare(old, copies) == "CURRENT" + activation.OTHERS_PENDING


def test_the_way_to_the_original_data_outlives_a_second_restore(tmp_path: Path) -> None:
    ensure_layout(tmp_path)
    config_file(tmp_path).write_text("PADOS_DB_NAME=first\n", encoding="utf-8")
    activation.activate(tmp_path, {"PADOS_DB_NAME": "second"})
    activation.activate(tmp_path, {"PADOS_DB_NAME": "third"})
    activation.switch_back(tmp_path)
    assert config_edit.read_config(config_file(tmp_path))["PADOS_DB_NAME"] == "second"
    activation.switch_back(tmp_path, original=True)
    assert config_edit.read_config(config_file(tmp_path))["PADOS_DB_NAME"] == "first"


def test_the_way_back_is_on_the_disk_before_the_configuration_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stopped in between, the record is there; an error in between puts the earlier record back."""
    ensure_layout(tmp_path)
    config_file(tmp_path).write_text("PADOS_DB_NAME=first\n", encoding="utf-8")
    activation.activate(tmp_path, {"PADOS_DB_NAME": "second"})
    record = tmp_path / "config" / activation.RECORD
    kept, seen = record.read_text(encoding="utf-8"), []

    def full(*_: object, **__: object) -> None:
        seen.append(json.loads(record.read_text(encoding="utf-8"))["before"])
        raise OSError("disk full")

    monkeypatch.setattr(activation, "update_config", full)
    with pytest.raises(OSError, match="disk full"):
        activation.activate(tmp_path, {"PADOS_DB_NAME": "third"})
    assert seen == [{"PADOS_DB_NAME": "second"}] and record.read_text(encoding="utf-8") == kept


def test_nothing_to_switch_back(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="NOTHING_TO_SWITCH_BACK"):
        activation.switch_back(tmp_path)
