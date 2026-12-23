# SPDX-License-Identifier: AGPL-3.0-only
"""The encrypted container: who can open it, and that no change to it goes unnoticed."""
from __future__ import annotations

import io
import json
import struct
from pathlib import Path

import pytest

from pados.install import backup_crypto as crypto
from pados.install.backup_errors import BackupError

COST = crypto.KdfCost(19 * 1024, 1, 1)
OWNER = crypto.passphrase("correct horse battery")
RECOVERY = crypto.new_recovery_key()
BODY = bytes(range(256)) * 10240  # 2.5 chunks


def _sealed(body: bytes = BODY, *, recovery: bool = True) -> bytes:
    target = io.BytesIO()
    opened = crypto.begin(target, OWNER, recovery=crypto.recovery_secret(RECOVERY) if recovery else None, cost=COST)
    writer = crypto.ChunkWriter(target, opened)
    writer.write(body)
    writer.finish()
    return target.getvalue()


def _read(data: bytes, secret: crypto.Secret = OWNER) -> bytes:
    source = io.BytesIO(data)
    return b"".join(crypto.chunks(source, crypto.unlock(source, secret)))


def _content_start(data: bytes) -> int:
    return 12 + struct.unpack(">I", data[8:12])[0] + 2 * crypto.KEY_AREA_BYTES


SEALED = _sealed()
START = _content_start(SEALED)
CHUNK = crypto.CHUNK_BYTES + crypto.TAG_BYTES


@pytest.mark.parametrize("size", [0, 1, crypto.CHUNK_BYTES - 1, crypto.CHUNK_BYTES, crypto.CHUNK_BYTES + 1])
def test_content_of_every_size_round_trips(size: int) -> None:
    assert _read(_sealed(BODY[:size], recovery=False)) == BODY[:size]


def test_either_key_opens_it_and_nothing_else_does() -> None:
    assert _read(SEALED) == _read(SEALED, crypto.recovery_secret(RECOVERY)) == BODY
    for wrong in (crypto.passphrase("correct horse batterz"), crypto.recovery_secret(crypto.new_recovery_key())):
        with pytest.raises(BackupError, match="^BACKUP_KEY_REFUSED$"):
            _read(SEALED, wrong)
    with pytest.raises(BackupError, match="^BACKUP_HAS_NO_RECOVERY_KEY$"):
        _read(_sealed(b"x", recovery=False), crypto.recovery_secret(RECOVERY))


def test_the_same_passphrase_typed_on_another_system_opens_it() -> None:
    composed, decomposed = "caf\u00e9 au lait 2026", "cafe\u0301 au lait 2026"
    target = io.BytesIO()
    crypto.ChunkWriter(target, crypto.begin(target, crypto.passphrase(composed), cost=COST)).finish()
    assert _read(target.getvalue(), crypto.passphrase(decomposed)) == b""


@pytest.mark.parametrize("position", [0, 9, 20, START - 2 * crypto.KEY_AREA_BYTES - 9, START, START + 5, START + CHUNK - 1, START + CHUNK,
                                      START + 2 * CHUNK + 7, len(SEALED) - 1])
def test_a_changed_byte_is_noticed_in_every_part(position: int) -> None:
    data = bytearray(SEALED)
    data[position] ^= 1
    with pytest.raises(BackupError):
        _read(bytes(data))


@pytest.mark.parametrize("length", [0, 7, 100, START - 1, START, START + 5, START + CHUNK, START + 2 * CHUNK,
                                    len(SEALED) - 1])
def test_a_shortened_file_is_noticed(length: int) -> None:
    with pytest.raises(BackupError):
        _read(SEALED[:length])


def test_reordered_repeated_added_and_foreign_chunks_are_noticed() -> None:
    head, body = SEALED[:START], SEALED[START:]
    one, two, last = body[:CHUNK], body[CHUNK:2 * CHUNK], body[2 * CHUNK:]
    other = _sealed()[START:]
    for changed in (two + one + last, one + one + last, one + last, one + two + last + b"\0",
                    one + two + last + last, one + other[CHUNK:2 * CHUNK] + last, other):
        with pytest.raises(BackupError, match="^BACKUP_DAMAGED_OR_INCOMPLETE$"):
            _read(head + changed)


def test_the_key_area_of_another_backup_does_not_fit() -> None:
    other = _sealed()
    area = slice(START - 2 * crypto.KEY_AREA_BYTES, START)
    with pytest.raises(BackupError, match="^BACKUP_KEY_REFUSED$"):
        _read(SEALED[:area.start] + other[area] + SEALED[START:])


def test_one_damaged_key_area_is_survived_and_reported_and_two_are_not() -> None:
    first = START - 2 * crypto.KEY_AREA_BYTES
    one = SEALED[:first] + b"\0" * crypto.KEY_AREA_BYTES + SEALED[first + crypto.KEY_AREA_BYTES:]
    assert _read(one) == BODY
    assert not crypto.unlock(io.BytesIO(one), OWNER).key_area_intact
    with pytest.raises(BackupError, match="^BACKUP_KEY_AREA_DAMAGED$"):
        _read(SEALED[:first] + b"\0" * 2 * crypto.KEY_AREA_BYTES + SEALED[START:])


def test_removing_the_recovery_slot_is_noticed() -> None:
    first = START - 2 * crypto.KEY_AREA_BYTES
    area = json.loads(SEALED[first:first + crypto.KEY_AREA_BYTES].rstrip(b"\0"))
    cut = crypto._canonical({**area, "slots": area["slots"][:1]}).ljust(crypto.KEY_AREA_BYTES, b"\0")
    with pytest.raises(BackupError, match="^BACKUP_KEY_REFUSED$"):
        _read(SEALED[:first] + cut * 2 + SEALED[START:])


@pytest.mark.parametrize("change", [{"memory_kib": 64 * 1024 * 1024}, {"iterations": 10**9}, {"lanes": 1000},
                                    {"memory_kib": 8}, {"memory_kib": "many"}, {"iterations": True}])
def test_a_file_cannot_make_this_computer_spend_without_limit(change: dict[str, object],
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    first = START - 2 * crypto.KEY_AREA_BYTES
    area = json.loads(SEALED[first:first + crypto.KEY_AREA_BYTES].rstrip(b"\0"))
    area["slots"][0] |= change
    changed = crypto._canonical(area).ljust(crypto.KEY_AREA_BYTES, b"\0")
    monkeypatch.setattr(crypto, "Argon2id", lambda **_: pytest.fail("the parameters were used"))
    with pytest.raises(BackupError, match="^BACKUP_KDF_PARAMETERS_REFUSED$"):
        _read(SEALED[:first] + changed * 2 + SEALED[START:])


def test_a_new_passphrase_replaces_the_old_one_and_keeps_the_content_and_the_recovery_key(tmp_path: object) -> None:
    path = tmp_path / "b"  # type: ignore[operator]
    path.write_bytes(SEALED)
    new = crypto.passphrase("another long passphrase")
    with path.open("r+b") as handle:
        crypto.rekey(handle, crypto.unlock(handle, OWNER), new, cost=COST)
    data = path.read_bytes()
    assert data[START:] == SEALED[START:]
    assert _read(data, new) == _read(data, crypto.recovery_secret(RECOVERY)) == BODY
    with pytest.raises(BackupError, match="^BACKUP_KEY_REFUSED$"):
        _read(data)


@pytest.mark.parametrize("writes", [0, 1])
def test_a_passphrase_change_that_stops_halfway_leaves_a_readable_backup(tmp_path: object, writes: int,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "b"  # type: ignore[operator]
    path.write_bytes(SEALED)
    done: list[int] = []

    def stops(descriptor: int) -> None:
        if len(done) == writes:
            raise KeyboardInterrupt
        done.append(descriptor)

    monkeypatch.setattr(crypto.os, "fsync", stops)
    new = crypto.passphrase("another long passphrase")
    with path.open("r+b") as handle, pytest.raises(KeyboardInterrupt):
        crypto.rekey(handle, crypto.unlock(handle, OWNER), new, cost=COST)
    assert _read(path.read_bytes(), new) == BODY
    assert _read(path.read_bytes(), crypto.recovery_secret(RECOVERY)) == BODY


def test_a_mistyped_recovery_key_is_told_apart_from_a_wrong_one() -> None:
    assert crypto.recovery_secret(RECOVERY.lower().replace("-", " ")) == crypto.recovery_secret(RECOVERY)
    swapped = ("1" if RECOVERY[0] != "1" else "2") + RECOVERY[1:]
    for typed in (swapped, RECOVERY[:-1], "", "U" * 56):
        with pytest.raises(BackupError, match="^RECOVERY_KEY_MISTYPED$"):
            crypto.recovery_secret(typed)


def test_secrets_never_render() -> None:
    opened = crypto.unlock(io.BytesIO(SEALED), OWNER)
    assert "correct" not in repr(OWNER) and opened.data_key.hex() not in repr(opened)
    assert repr(opened.data_key) not in repr(opened)


def _with_first_copy(change: dict[str, object]) -> bytes:
    first = START - 2 * crypto.KEY_AREA_BYTES
    area = json.loads(SEALED[first:first + crypto.KEY_AREA_BYTES].rstrip(b"\0"))
    area["slots"][0] |= change
    changed = crypto._canonical(area).ljust(crypto.KEY_AREA_BYTES, b"\0")
    return SEALED[:first] + changed + SEALED[first + crypto.KEY_AREA_BYTES:]


@pytest.mark.parametrize("change", [{"iterations": 0}, {"salt": "00" * 16}])
def test_a_copy_that_reads_well_but_does_not_open_leaves_the_other_one_in_use(change: dict[str, object]) -> None:
    assert _read(_with_first_copy(change)) == BODY


def test_a_passphrase_change_never_overwrites_the_only_copy_that_opens(tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "b"
    path.write_bytes(_with_first_copy({"salt": "00" * 16}))

    def stops(_descriptor: int) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(crypto.os, "fsync", stops)
    with path.open("r+b") as handle, pytest.raises(KeyboardInterrupt):
        crypto.rekey(handle, crypto.unlock(handle, OWNER), crypto.passphrase("another long passphrase"), cost=COST)
    first, second = START - 2 * crypto.KEY_AREA_BYTES, START - crypto.KEY_AREA_BYTES
    data = path.read_bytes()
    assert data[second:START] == SEALED[second:START] and data[first:second] != SEALED[first:second]
    # A write that power loss cut off inside the first copy does not matter: the second still opens.
    assert _read(data[:first + 100] + b"\0" * (crypto.KEY_AREA_BYTES - 100) + data[second:]) == BODY


@pytest.mark.parametrize("data", [crypto.MAGIC + struct.pack(">I", 4096) + b"[" * 4096,
                                  SEALED[:START - 2 * crypto.KEY_AREA_BYTES] + b"[" * 2 * crypto.KEY_AREA_BYTES])
def test_deeply_nested_json_is_damage_and_not_a_crash(data: bytes) -> None:
    assert not crypto.looks_complete(io.BytesIO(data))
    with pytest.raises(BackupError):
        _read(data)
