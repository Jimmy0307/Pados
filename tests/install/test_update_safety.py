# SPDX-License-Identifier: AGPL-3.0-only
"""An update of a filled database that an older PADOS made: backup, migration, the way back, and a restored copy put to
use. Real databases on the private PostgreSQL, so this runs where the component was built."""
from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from pados.config import Settings, get_settings
from pados.install import activation, backup, backup_targets, config_edit, credentials, database, local_postgres, update_safety
from pados.install.backup_errors import BackupError
from pados.install.credentials import FileStore
from pados.install.home import config_file, ensure_layout
from pados.install.local_postgres import Cluster, Component

BUILT = Path(__file__).resolve().parents[2] / "packages" / "installer" / "build" / "postgres"
pytestmark = pytest.mark.skipif(os.name != "nt" or not (BUILT / "component.json").is_file(),
                                reason="the PostgreSQL component is not built")
OLD = {"PADOS_OPERATIONAL_REVISION": "20260808_0013", "PADOS_CORPUS_REVISION": "20260730_0011"}
KNOWN = "An older project"


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Cluster, FileStore, int]]:
    home = tmp_path_factory.mktemp("update")
    ensure_layout(home)
    cluster, store = Cluster(home, Component(BUILT)), credentials.file_store(home)
    cluster.create(store, local_postgres.free_port())
    yield cluster, store, cluster.start(0)
    cluster.stop()


@pytest.fixture
def old(server: tuple[Cluster, FileStore, int], request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    """A filled installation at older revisions, whose proof database does not have a schema yet."""
    cluster, store, port = server
    name = f"pados_t{abs(hash(request.node.name)) % 10**8}"
    values = {"PADOS_HOME": str(cluster.home), "PADOS_CONFIG_FILE": str(config_file(cluster.home)), "PADOS_DB_HOST": "127.0.0.1",
              "PADOS_DB_PORT": str(port), "PADOS_DB_USER": "pados", "PADOS_DB_PASSWORD": store.get(credentials.DATABASE) or "",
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
    activation.activate(home, dict(result["settings"]))
    now = config_edit.read_config(config_file(home))
    assert now["PADOS_OPERATIONAL_DATABASE_NAME"] == databases["operational"] and _names(old, databases["operational"]) == [KNOWN]
    assert activation.switch_back(home)["status"] == "SWITCHED_BACK"
    assert config_edit.read_config(config_file(home)) == before
    activation.switch_back(home)  # and forward again
    assert config_edit.read_config(config_file(home)) == now


def test_nothing_to_switch_back(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="NOTHING_TO_SWITCH_BACK"):
        activation.switch_back(tmp_path)
