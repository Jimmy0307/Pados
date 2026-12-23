# SPDX-License-Identifier: AGPL-3.0-only
"""How a passphrase is read, and that no command line, environment or output carries it."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pados.install import backup_cli, backup_crypto, backup_encrypted, backup_keys, cli
from pados.install.backup_errors import BackupError
from pados.install.backup_keys import KeySource

PHRASE = "correct horse battery"


def _container(path: Path, *, recovery: str | None = None) -> Path:
    with path.open("wb") as handle:
        opened = backup_crypto.begin(handle, backup_crypto.passphrase(PHRASE),
                                     recovery=backup_crypto.recovery_secret(recovery) if recovery else None,
                                     cost=backup_crypto.KdfCost(19 * 1024, 1, 1))
        backup_crypto.ChunkWriter(handle, opened).finish()
    return path


def _file(path: Path, content: bytes) -> Path:
    path.write_bytes(content)
    return path


@pytest.mark.parametrize("content", [b"correct horse battery", b"correct horse battery\r\n",
                                     b"\xef\xbb\xbfcorrect horse battery\n"])
def test_a_passphrase_file_may_end_like_editors_end_it(tmp_path: Path, content: bytes) -> None:
    source = KeySource(_file(tmp_path / "p", content))
    assert backup_keys.new_passphrase(source) == backup_keys.existing_key(source, recovery=False)
    assert backup_keys.new_passphrase(source).value == PHRASE


@pytest.mark.parametrize(("content", "code"), [
    (b"", "KEY_SOURCE_NOT_ONE_LINE"), (b"one line is here\ntwo lines are here\n", "KEY_SOURCE_NOT_ONE_LINE"),
    ("a passphrase in utf-16".encode("utf-16"), "KEY_SOURCE_NOT_UTF8"), (b"x" * 5000, "PASSPHRASE_TOO_LONG"),
    (b"short", "PASSPHRASE_TOO_SHORT")])
def test_an_unusable_passphrase_file_is_named(tmp_path: Path, content: bytes, code: str) -> None:
    with pytest.raises(BackupError, match=f"^{code}$"):
        backup_keys.new_passphrase(KeySource(_file(tmp_path / "p", content)))


def test_a_descriptor_is_read_to_its_end() -> None:
    reader, writer = os.pipe()
    os.write(writer, b"correct horse ")
    os.write(writer, b"battery\n")
    os.close(writer)
    assert backup_keys.new_passphrase(KeySource(descriptor=reader)).value == PHRASE


def test_a_typed_passphrase_is_asked_twice_and_never_echoed(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([PHRASE, PHRASE, PHRASE, "correct horse batterz"])
    monkeypatch.setattr(backup_keys.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(backup_keys.getpass, "getpass", lambda *_, **__: next(answers))
    assert backup_keys.new_passphrase(KeySource()).value == PHRASE
    with pytest.raises(BackupError, match="^PASSPHRASES_DIFFER$"):
        backup_keys.new_passphrase(KeySource())

    def visible(*_: object, **__: object) -> str:
        backup_keys.warnings.warn("echo", backup_keys.getpass.GetPassWarning, stacklevel=1)
        return PHRASE

    monkeypatch.setattr(backup_keys.getpass, "getpass", visible)
    with pytest.raises(BackupError, match="^PASSPHRASE_NEEDS_A_TERMINAL$"):
        backup_keys.new_passphrase(KeySource())


def test_without_a_terminal_nothing_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup_keys.sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(BackupError, match="^PASSPHRASE_NEEDS_A_TERMINAL$"):
        backup_keys.existing_key(KeySource(), recovery=False)
    monkeypatch.setattr(backup_keys.sys.stderr, "isatty", lambda: False, raising=False)
    with pytest.raises(BackupError, match="^RECOVERY_KEY_NEEDS_A_TERMINAL$"):
        backup_keys.RecoveryKeyOutput(None)


def test_a_recovery_key_file_is_new_and_private(tmp_path: Path) -> None:
    output, key = backup_keys.RecoveryKeyOutput(tmp_path / "key"), backup_crypto.new_recovery_key()
    output.show(key)
    assert backup_keys.existing_key(KeySource(tmp_path / "key"), recovery=True) == backup_crypto.recovery_secret(key)
    if os.name != "nt":
        assert (tmp_path / "key").stat().st_mode & 0o077 == 0
    with pytest.raises(BackupError, match="^RECOVERY_KEY_FILE_NOT_NEW$"):
        backup_keys.RecoveryKeyOutput(tmp_path / "key")


def test_the_parser_offers_no_option_for_a_key_itself() -> None:
    text = {action.dest for parser in cli.build_parser()._subparsers._group_actions[0].choices.values()  # type: ignore[union-attr]
            for action in parser._actions}
    assert {"passphrase_file", "passphrase_fd", "recovery_key_file"} <= text
    assert not text & {"passphrase", "password", "key"}


def test_a_lost_key_is_explained_and_the_wrong_one_is_not_repeated(tmp_path: Path,
                                                                   capsys: pytest.CaptureFixture[str]) -> None:
    source, wrong = _container(tmp_path / "b"), _file(tmp_path / "w", b"my secret guess 1234\n")
    assert cli.main(["backup", "--verify", str(source), "--passphrase-file", str(wrong)]) == 2
    printed = capsys.readouterr()
    answer = json.loads(printed.out)
    assert answer["code"] == "BACKUP_KEY_REFUSED" and "PADOS keeps no copy" in answer["message"]
    assert "guess" not in printed.out + printed.err


def test_a_key_without_encrypt_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    phrase = _file(tmp_path / "p", PHRASE.encode())
    assert cli.main(["backup", "--to", str(tmp_path / "set"), "--passphrase-file", str(phrase)]) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "ENCRYPT_NOT_REQUESTED"
    assert not (tmp_path / "set").exists()


def test_the_passphrase_is_changed_from_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    key = backup_crypto.new_recovery_key()
    source = _container(tmp_path / "b", recovery=key)
    old, new = _file(tmp_path / "old", key.encode()), _file(tmp_path / "new", b"another long passphrase")
    assert cli.main(["backup", "--change-passphrase", str(source), "--use-recovery-key", "--recovery-key-file",
                     str(old), "--new-passphrase-file", str(new)]) == 0
    printed = capsys.readouterr().out
    assert json.loads(printed)["recovery_key"] is True and "another" not in printed and key not in printed
    with source.open("rb") as handle:
        backup_crypto.unlock(handle, backup_crypto.passphrase("another long passphrase"))


def test_messages_exist_only_for_known_codes() -> None:
    assert backup_cli.message("PG_DUMP_FAILED", backup_cli.BACKUP_FAILED) == backup_cli.BACKUP_FAILED
    assert backup_encrypted.is_encrypted(Path("does-not-exist")) is False
