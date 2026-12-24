# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

import pytest

from pados.config import Settings
from pados.install import backup, backup_archive, backup_places, backup_targets
from pados.install.backup import BackupError
from pados.owner_settings import SCHEMA


def _manifest(root: Path, document: dict[str, object]) -> None:
    (root / backup.MANIFEST).write_text(json.dumps(document), encoding="utf-8")
    (root / backup.SEAL).write_text(hashlib.sha256((root / backup.MANIFEST).read_bytes()).hexdigest(), encoding="ascii")


@pytest.mark.parametrize("path", ["../outside", "/etc/passwd", "a/../../b"])
def test_a_manifest_cannot_name_a_path_outside_the_set(tmp_path: Path, path: str) -> None:
    _manifest(tmp_path, {"schema": backup.SCHEMA, "databases": [], "files": [{"path": path, "sha256": "0" * 64}]})
    with pytest.raises(BackupError, match="^BACKUP_MANIFEST_INVALID$"):
        backup.verify(tmp_path)


@pytest.mark.parametrize("name", ['x"; DROP DATABASE y; --', "UPPER", ""])
def test_a_manifest_cannot_smuggle_sql_through_a_database_name(tmp_path: Path, name: str) -> None:
    _manifest(tmp_path, {"schema": backup.SCHEMA, "files": [],
                         "databases": [{"lane": "operational", "database": name, "path": "a", "sha256": "0"}]})
    with pytest.raises(BackupError, match="^BACKUP_MANIFEST_INVALID$"):
        backup.verify(tmp_path)


def test_the_restore_suffix_is_checked_before_anything_else(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="^RESTORE_SUFFIX_INVALID$"):
        backup.restore(Settings(_env_file=None), tmp_path, suffix="a; drop", files_to=tmp_path / "f")


def test_missing_postgres_tools_are_named(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="^POSTGRES_CLIENT_TOOLS_NOT_FOUND$"):
        backup.Tools(str(tmp_path)).path("pg_dump")


class RecordingTools(backup.Tools):
    """Answers like the PostgreSQL programs and keeps every word that they were given."""

    words: list[str] = []  # noqa: RUF012 - one list for a frozen class; each test empties it

    def output(self, settings: Settings, name: str, arguments: Sequence[str]) -> Iterator[bytes]:
        self.words.extend(arguments)
        yield from (b"PGDMP", b" and the rest")

    def feed(self, settings: Settings, name: str, arguments: Sequence[str], blocks: Iterable[bytes]) -> None:
        self.words.extend(arguments)

    def run(self, settings: Settings, name: str, arguments: Sequence[str]) -> str:
        self.words.extend(arguments)
        return ""


def test_the_dump_program_never_gets_the_name_of_the_backup_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows pg_dump reads only the letters of the system's code page: it could not open a file in such a folder."""
    RecordingTools.words.clear()
    monkeypatch.setattr(backup, "lanes_of", lambda *_: ({"operational": "op"}, []))
    monkeypatch.setattr(backup, "databases_of", lambda _: frozenset({"op"}))
    monkeypatch.setattr(backup, "revision_of", lambda *_: "rev")
    monkeypatch.setattr(backup_places, "folders_elsewhere", lambda *_: [])
    folder = tmp_path / "ไทย 한글"
    folder.mkdir()
    on_disk: list[int] = []
    monkeypatch.setattr(os, "fsync", lambda number: on_disk.append(os.fstat(number).st_size))
    backup._write_set(Settings(_env_file=None), RecordingTools(), folder, {}, [], None)
    assert on_disk == [len(b"PGDMP and the rest")]  # whole, and before the set is called created
    assert (folder / "operational.dump").read_bytes() == b"PGDMP and the rest"
    assert RecordingTools.words == ["--dbname", "op", "--format", "custom"]


def test_the_script_of_a_restore_has_a_name_that_the_programs_can_read(monkeypatch: pytest.MonkeyPatch) -> None:
    RecordingTools.words.clear()
    monkeypatch.setattr(backup_targets, "server_version", lambda *_: 160000)
    monkeypatch.setattr(backup_targets, "readable", lambda path: f"short:{path.name}")
    backup_targets.load(RecordingTools(), Settings(_env_file=None), "op", [b"PGDMP"])
    assert [word for word in RecordingTools.words if word.endswith("restore.sql")] == ["short:restore.sql"] * 2


def test_an_edited_manifest_is_noticed(tmp_path: Path) -> None:
    _manifest(tmp_path, {"schema": backup.SCHEMA, "databases": [], "files": []})
    assert backup.verify(tmp_path)["files"] == []
    (tmp_path / backup.MANIFEST).write_text(json.dumps({"schema": backup.SCHEMA, "databases": [], "files": [], "x": 1}),
                                            encoding="utf-8")
    with pytest.raises(BackupError, match="^BACKUP_CONTENT_MISMATCH$"):
        backup.verify(tmp_path)


def test_the_default_database_is_never_left_out_silently(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PADOS_DB_NAME", raising=False)
    settings = Settings(_env_file=None).model_copy(update={"operational_database_name": "op", "corpus_database_name": "co",
                                                           "product_database_name": ""})
    lanes, absent = backup.lanes_of(settings, frozenset({"op", "co", settings.db_name}))
    assert lanes == {"operational": "op", "corpus": "co", "default": settings.db_name} and absent == []
    assert backup.lanes_of(settings, frozenset({"op", "co"})) == ({"operational": "op", "corpus": "co"}, [settings.db_name])
    same = settings.model_copy(update={"db_name": "op"})
    assert backup.lanes_of(same, frozenset({"op", "co"}))[0] == {"operational": "op", "corpus": "co"}


def test_an_unreadable_directory_fails_the_backup(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="^BACKUP_DIRECTORY_UNREADABLE$"):
        list(backup.files_of(tmp_path / "gone"))


@pytest.mark.parametrize("path", ["C:/x", "a\\..\\b", "files/s/run 10:30.txt"])
def test_names_that_mean_something_else_on_windows_are_refused_there_only(tmp_path: Path, path: str,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup, "_WINDOWS", True)
    with pytest.raises(BackupError, match="^BACKUP_NAME_NOT_ALLOWED_ON_WINDOWS$"):
        backup._safe(tmp_path, path)
    document = {"schema": backup.SCHEMA, "databases": [], "files": [{"path": path, "sha256": "0" * 64}]}
    with pytest.raises(BackupError, match="^BACKUP_NAME_NOT_ALLOWED_ON_WINDOWS$"):
        backup.checked_manifest(document)
    monkeypatch.setattr(backup, "_WINDOWS", False)
    assert backup.checked_manifest(document) == document


def test_a_database_that_could_not_be_restored_is_refused_before_the_backup() -> None:
    settings = Settings(_env_file=None).model_copy(update={"operational_database_name": "pados-dev"})
    with pytest.raises(BackupError, match="^BACKUP_DATABASE_NAME_NOT_SUPPORTED$"):
        backup.lanes_of(settings, frozenset({"pados-dev"}))


def test_a_file_name_that_is_not_utf8_survives_the_container() -> None:
    kept = bytearray()

    class Sink:
        def write(self, data: bytes) -> None:
            kept.extend(data)

    name = b"files/s/caf\xe9".decode("utf-8", "surrogateescape")
    backup_archive.add(Sink(), name, [b"x"])
    assert [entry.name for entry in backup_archive.entries(iter([bytes(kept)]))] == [name]


def test_saved_settings_behind_a_link_are_named_and_not_followed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = tmp_path / "settings.json"
    owner.write_text(json.dumps({"schema": SCHEMA, "revision": 0, "values": {}, "history": []}), encoding="utf-8")
    settings = Settings(_env_file=None, PADOS_SETTINGS_FILE=str(owner))
    links: dict[str, list[str]] = {}
    assert list(backup.saved_files(settings, {}, links)) == [("files/owner-settings/settings.json", owner)]
    assert links == {"owner-settings": []}
    monkeypatch.setattr(backup, "is_link", lambda path: path == owner)
    assert list(backup.saved_files(settings, {}, links)) == []
    assert links == {"owner-settings": ["settings.json"]}
