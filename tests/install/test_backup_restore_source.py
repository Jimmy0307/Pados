# SPDX-License-Identifier: AGPL-3.0-only
"""What a restore gives to PostgreSQL is what it checked, also when the backup is exchanged or changed in between.

PostgreSQL itself is replaced here: the question is only which bytes reach ``load``. The round trips against a real
server are in ``tests/integration/test_backup_restore_postgres.py``."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from pados.config import Settings
from pados.install import backup, backup_archive, backup_crypto, backup_encrypted, backup_targets
from pados.install.backup_errors import BackupError
from tests.windows_links import create_link_or_skip

OWNER = backup_crypto.passphrase("correct horse battery")
GOOD, OTHER = b"the dump that was checked", b"another genuine dump     "
SETTINGS = Settings(_env_file=None)


def _document(dump: bytes) -> dict[str, Any]:
    database = {"lane": "operational", "database": "op", "revision": ["r"], "path": "operational.dump", "bytes": len(dump),
                "sha256": hashlib.sha256(dump).hexdigest()}
    stored = {"path": "files/artifacts/sub/a.txt", "bytes": 1, "sha256": hashlib.sha256(b"x").hexdigest()}
    return {"schema": backup.SCHEMA, "encrypted": False, "databases": [database], "files": [stored], "left_out": {}}


def _sealed(path: Path, dump: bytes) -> Path:
    with path.open("wb") as handle:
        opened = backup_crypto.begin(handle, OWNER, cost=backup_crypto.KdfCost(19 * 1024, 1, 1))
        writer = backup_crypto.ChunkWriter(handle, opened)
        backup_archive.add(writer, "operational.dump", [dump])
        backup_archive.add(writer, "files/artifacts/sub/a.txt", [b"x"])
        backup_archive.add(writer, backup_encrypted.MANIFEST_ENTRY, [json.dumps(_document(dump)).encode()])
        writer.finish()
    return path


def _plain(path: Path, dump: bytes) -> Path:
    (path / "files" / "artifacts" / "sub").mkdir(parents=True)
    (path / "files" / "artifacts" / "sub" / "a.txt").write_bytes(b"x")
    (path / "operational.dump").write_bytes(dump)
    (path / backup.MANIFEST).write_text(json.dumps(_document(dump)), encoding="utf-8")
    (path / backup.SEAL).write_text(hashlib.sha256((path / backup.MANIFEST).read_bytes()).hexdigest(), encoding="ascii")
    return path


class Server:
    """Records what would have been executed, and runs ``between`` after the check and before the restore."""

    def __init__(self) -> None:
        self.executed: list[bytes] = []
        self.between: Callable[[Path], None] = lambda _directory: None

    @contextmanager
    def targets(self, *_: object, files_to: Path, **__: object) -> Iterator[backup_targets.Targets]:
        files_to.mkdir()
        self.between(files_to)
        yield backup_targets.Targets({"operational": "op_r1"}, files_to)

    def load(self, _client: object, _settings: object, _database: str, dump: Iterable[bytes]) -> None:
        for block in dump:
            self.executed.append(bytes(block))


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    fake = Server()
    monkeypatch.setattr(backup_targets, "new_targets", fake.targets)
    monkeypatch.setattr(backup_targets, "load", fake.load)
    monkeypatch.setattr(backup, "revision_of", lambda *_: ["r"])
    return fake


def test_an_exchanged_encrypted_backup_is_never_executed(server: Server, tmp_path: Path) -> None:
    source, other = _sealed(tmp_path / "a", GOOD), _sealed(tmp_path / "b", OTHER)  # both open with the same passphrase
    server.between = lambda _directory: source.write_bytes(other.read_bytes()) and None
    with pytest.raises(BackupError, match="^BACKUP_DAMAGED_OR_INCOMPLETE$"):
        backup_encrypted.restore(SETTINGS, source, OWNER, suffix="r1", files_to=tmp_path / "out")
    assert server.executed == []


def test_an_exchanged_readable_backup_is_never_executed(server: Server, tmp_path: Path) -> None:
    source = _plain(tmp_path / "a", GOOD)
    server.between = lambda _directory: (source / "operational.dump").write_bytes(OTHER) and None
    with pytest.raises(BackupError, match="^BACKUP_CONTENT_MISMATCH$"):
        backup.restore(SETTINGS, source, suffix="r1", files_to=tmp_path / "out")
    assert server.executed == []


def test_an_unchanged_backup_is_restored_and_leaves_no_copy_of_its_dump(server: Server, tmp_path: Path) -> None:
    backup_encrypted.restore(SETTINGS, _sealed(tmp_path / "a", GOOD), OWNER, suffix="r1", files_to=tmp_path / "one")
    backup.restore(SETTINGS, _plain(tmp_path / "b", GOOD), suffix="r1", files_to=tmp_path / "two")
    assert b"".join(server.executed) == GOOD * 2
    for out in ("one", "two"):
        assert [path.name for path in (tmp_path / out).rglob("*") if path.is_file()] == ["a.txt"]


def test_a_restored_file_does_not_follow_a_link(server: Server, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()

    server.between = lambda directory: create_link_or_skip(outside, directory / "artifacts", directory=True)
    with pytest.raises(BackupError, match="^RESTORE_NOT_WRITTEN$"):
        backup.restore(SETTINGS, _plain(tmp_path / "a", GOOD), suffix="r1", files_to=tmp_path / "out")
    assert list(outside.iterdir()) == []
