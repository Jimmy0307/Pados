# SPDX-License-Identifier: AGPL-3.0-only
"""How a passphrase or recovery key enters and leaves: the terminal, or a file or descriptor the owner names.

Never the command line (other programs can read it), never an environment variable (child programs inherit it), and
never a PADOS file or log. PADOS keeps no copy, so nothing here can bring back a lost key.
"""
from __future__ import annotations

import getpass
import os
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path

from pados.identity import fs_security
from pados.install import backup_crypto
from pados.install.backup_crypto import Secret
from pados.install.backup_errors import BackupError
from pados.install.backup_process import disk_code

_MAX_BYTES = 4096


@dataclass(frozen=True)
class KeySource:
    """Where to read one secret. With neither a file nor a descriptor it is typed at the terminal."""

    file: Path | None = None
    descriptor: int | None = None


def _from_descriptor(descriptor: int) -> bytes:
    data = b""
    with os.fdopen(descriptor, "rb", closefd=descriptor > 2) as handle:
        while len(data) <= _MAX_BYTES and (part := handle.read(_MAX_BYTES)):
            data += part
    return data


def _typed(prompt: str) -> str:
    if not sys.stdin.isatty():
        raise BackupError("PASSPHRASE_NEEDS_A_TERMINAL")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)  # raised when the input would be visible
            return getpass.getpass(prompt, stream=sys.stderr)
    except (getpass.GetPassWarning, EOFError):
        raise BackupError("PASSPHRASE_NEEDS_A_TERMINAL") from None


def _read(source: KeySource) -> str:
    try:
        if source.descriptor is not None:
            data = _from_descriptor(source.descriptor)
        else:
            assert source.file is not None
            with source.file.open("rb") as handle:
                data = handle.read(_MAX_BYTES + 1)
    except OSError:
        raise BackupError("KEY_SOURCE_NOT_READABLE") from None
    if len(data) > _MAX_BYTES:
        raise BackupError("PASSPHRASE_TOO_LONG")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise BackupError("KEY_SOURCE_NOT_UTF8") from None
    line = text.removesuffix("\n").removesuffix("\r")
    if not line or "\n" in line:
        raise BackupError("KEY_SOURCE_NOT_ONE_LINE")
    return line


def _entered(source: KeySource, prompt: str) -> str:
    return _typed(prompt) if source.file is None and source.descriptor is None else _read(source)


def new_passphrase(source: KeySource) -> Secret:
    """A passphrase for a new backup; typed twice, because a slip would make the backup unreadable."""
    first = _entered(source, "New backup passphrase (not shown): ")
    checked = backup_crypto.passphrase(first)
    if source.file is None and source.descriptor is None and _typed("Repeat the passphrase: ") != first:
        raise BackupError("PASSPHRASES_DIFFER")
    return checked


def existing_key(source: KeySource, *, recovery: bool) -> Secret:
    if recovery:
        return backup_crypto.recovery_secret(_entered(source, "Recovery key (not shown): "))
    typed = _entered(source, "Backup passphrase (not shown): ")
    return backup_crypto.passphrase(typed) if len(typed) >= backup_crypto.MIN_PASSPHRASE else _refused()


def _refused() -> Secret:
    raise BackupError("BACKUP_KEY_REFUSED")  # no backup has a passphrase this short


class RecoveryKeyOutput:
    """Checked before the backup starts, used once when it is complete."""

    def __init__(self, file: Path | None) -> None:
        self._file = file
        if file is None:
            if not sys.stderr.isatty():
                raise BackupError("RECOVERY_KEY_NEEDS_A_TERMINAL")
        elif os.path.lexists(file) or not file.resolve().parent.is_dir():
            raise BackupError("RECOVERY_KEY_FILE_NOT_NEW")

    def show(self, key: str) -> None:
        if self._file is None:
            sys.stderr.write("\nRecovery key, shown only this once. Write it down and keep it apart from the backup:\n\n"
                             f"  {key}\n\n")
            sys.stderr.flush()
            return
        try:
            with os.fdopen(fs_security.create_private_file(self._file), "w", encoding="ascii") as handle:
                handle.write(key + "\n")
                handle.flush()
                os.fsync(handle.fileno())  # nothing can show this key a second time
        except FileExistsError:
            raise BackupError("RECOVERY_KEY_FILE_NOT_NEW") from None
        except fs_security.StoreInsecure:
            raise BackupError("RECOVERY_KEY_NOT_WRITTEN") from None
        except OSError as error:
            raise BackupError(disk_code(error, "RECOVERY_KEY_NOT_WRITTEN")) from None
