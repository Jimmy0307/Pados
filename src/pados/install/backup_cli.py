# SPDX-License-Identifier: AGPL-3.0-only
"""The ``backup`` and ``restore`` commands of ``python -m pados.install``."""
from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.install import activation, backup, backup_crypto, backup_encrypted, backup_keys, backup_targets
from pados.install.backup_errors import KEY_MESSAGES, BackupError
from pados.install.backup_keys import KeySource
from pados.install.envfile import CONFIG_FILE_KEY

__all__ = ["BACKUP_FAILED", "RESTORE_FAILED", "BackupError", "add_arguments", "message", "run_backup", "run_restore"]
BACKUP_FAILED = "The backup was not completed."
RESTORE_FAILED = "The backup was not restored; existing data was not changed."
_ANSWER_SECONDS = 5.0
_ANSWER_BYTES = 64 * 1024
SettingsOf = Callable[[argparse.Namespace], Settings]


def add_arguments(saved: argparse.ArgumentParser, restored: argparse.ArgumentParser) -> None:
    action = saved.add_mutually_exclusive_group(required=True)
    action.add_argument("--to", default=None, help="a new directory, or with --encrypt a new file, for the backup")
    action.add_argument("--verify", default=None, help="check an existing backup instead")
    action.add_argument("--change-passphrase", default=None, help="give an encrypted backup another passphrase")
    saved.add_argument("--encrypt", action="store_true", help="write one file that only your passphrase opens")
    saved.add_argument("--recovery-key", action="store_true",
                       help="with --encrypt: also make a recovery key, shown once")
    saved.add_argument("--without-projects", action="store_true",
                       help="leave out the project folders below PADOS_PRODUCT_WORKSPACE_ROOT")
    saved.add_argument("--new-passphrase-file", type=Path, default=None, help="with --change-passphrase")
    restored.add_argument("--from", dest="source", required=True, help="the backup")
    restored.add_argument("--suffix", required=True, help="databases are created as <name>_<suffix>")
    restored.add_argument("--files-to", required=True, help="a new directory for the stored files")
    restored.add_argument("--activate", action="store_true",
                          help="then use the restored data here: change config/pados.env and keep the old file")
    for item in (saved, restored):
        source = item.add_mutually_exclusive_group()
        source.add_argument("--passphrase-file", type=Path, default=None, help="read the passphrase from this file")
        source.add_argument("--passphrase-fd", type=int, default=None, help="read it from this open descriptor")
        item.add_argument("--use-recovery-key", action="store_true", help="open the backup with its recovery key")
        item.add_argument("--recovery-key-file", type=Path, default=None,
                          help="the recovery key: a new file to write with --recovery-key, else the file to read")
        item.add_argument("--pg-bin", default=None, help="directory of pg_dump, pg_restore and psql (default: PATH)")
        item.add_argument("--from-environment", action="store_true", help="a checkout: read PADOS_* variables only")


def message(code: str, otherwise: str) -> str:
    return f"{otherwise} {KEY_MESSAGES[code]}" if code in KEY_MESSAGES else otherwise


def _passphrase_source(args: argparse.Namespace) -> KeySource:
    return KeySource(args.passphrase_file, args.passphrase_fd)


def _existing_key(args: argparse.Namespace) -> backup_crypto.Secret:
    source = KeySource(args.recovery_key_file) if args.use_recovery_key else _passphrase_source(args)
    return backup_keys.existing_key(source, recovery=args.use_recovery_key)


def refuse_while_running(settings: Settings) -> None:
    """Refuse a backup while the PADOS API answers at its configured address.

    ``pados backup`` already looks for its own server; this also covers a checkout and a server started another way. It
    cannot see a program that writes without the API, such as a compute node: stopping those stays with the operator."""
    connection = HTTPConnection(settings.api_host, settings.api_port, timeout=_ANSWER_SECONDS)
    try:
        connection.request("GET", "/health/live")
        answer = json.loads(connection.getresponse().read(_ANSWER_BYTES))
    except TimeoutError:  # something holds the port and is too busy to answer: it may well be PADOS
        raise BackupError("SERVICES_RUNNING") from None
    except (OSError, HTTPException, ValueError):  # nothing listens, or it is another program
        return
    finally:
        connection.close()
    if isinstance(answer, dict) and answer.get("service") == "pados-api":
        raise BackupError("SERVICES_RUNNING")


def _summary(manifest: dict[str, Any]) -> dict[str, Any]:
    result = {"status": "VERIFIED", "created_at": manifest["created_at"], "encrypted": manifest["encrypted"],
              "databases": [item["lane"] for item in manifest["databases"]], "files": len(manifest["files"])}
    return {**result, "key_area": manifest["key_area"]} if manifest["encrypted"] else result


def _create_encrypted(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    output = backup_keys.RecoveryKeyOutput(args.recovery_key_file) if args.recovery_key else None
    owner = backup_keys.new_passphrase(_passphrase_source(args))
    key = backup_crypto.new_recovery_key() if output else None
    result = backup_encrypted.create(settings, Path(args.to), owner, tools=backup.Tools(args.pg_bin),
                                     recovery=backup_crypto.recovery_secret(key) if key else None)
    if output and key:
        output.show(key)
    return result


def _what_to_save(args: argparse.Namespace, settings: Settings) -> Settings:
    refuse_while_running(settings)
    # Without a workspace every project folder counts as one the owner keeps elsewhere: named, not copied.
    return settings.model_copy(update={"product_workspace_root": ""}) if args.without_projects else settings


def run_backup(args: argparse.Namespace, settings_of: SettingsOf) -> dict[str, Any]:
    if args.change_passphrase:
        opened_with = _existing_key(args)
        new = backup_keys.new_passphrase(KeySource(args.new_passphrase_file))
        return backup_encrypted.change_passphrase(Path(args.change_passphrase), opened_with, new)
    if args.verify:
        source = Path(args.verify)
        return _summary(backup_encrypted.verify(source, _existing_key(args)) if backup_encrypted.is_encrypted(source)
                        else backup.verify(source))
    if args.encrypt:
        settings = _what_to_save(args, settings_of(args))
        return _create_encrypted(args, settings)
    if args.recovery_key or args.passphrase_file or args.passphrase_fd is not None:
        raise BackupError("ENCRYPT_NOT_REQUESTED")  # never write plaintext for someone who gave a key
    settings = _what_to_save(args, settings_of(args))
    return backup.create(settings, Path(args.to), tools=backup.Tools(args.pg_bin))


def run_restore(args: argparse.Namespace, settings_of: SettingsOf) -> dict[str, Any]:
    if not args.activate:
        return _restore(args, settings_of(args))
    if args.from_environment:
        raise BackupError("ACTIVATE_NEEDS_AN_INSTALLATION")
    settings, config = settings_of(args), Path(os.environ.get(CONFIG_FILE_KEY, ""))
    backup_targets.check_suffix(args.suffix)  # it becomes part of a file name
    activation.check(config, args.suffix)
    refuse_while_running(settings)
    result = _restore(args, settings)
    try:
        active = activation.activate(config, args.suffix, result["settings"])
    except BackupError as error:  # the data is restored; only the switch is missing
        return {**result, "activation": {"status": "NOT_ACTIVATED", "code": error.code}}
    return {**result, "activation": active, "next": "Follow the checklist, then run: pados doctor"}


def _restore(args: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    source, files_to, tools = Path(args.source), Path(args.files_to), backup.Tools(args.pg_bin)
    if backup_encrypted.is_encrypted(source):
        return backup_encrypted.restore(settings, source, _existing_key(args), suffix=args.suffix,
                                        files_to=files_to, tools=tools)
    return backup.restore(settings, source, suffix=args.suffix, files_to=files_to, tools=tools)
