# SPDX-License-Identifier: AGPL-3.0-only
"""The ``backup`` and ``restore`` commands of ``python -m pados.install``."""
from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.install import activation, backup, backup_crypto, backup_encrypted, backup_keys
from pados.install.backup_errors import KEY_MESSAGES, BackupError
from pados.install.backup_keys import KeySource
from pados.install.envfile import read_config
from pados.install.home import config_file, resolve_home
from pados.install.move_checklist import checklist

__all__ = ["BACKUP_FAILED", "RESTORE_FAILED", "BackupError", "add_arguments", "message", "run_backup", "run_restore"]
BACKUP_FAILED = "The backup was not completed."
RESTORE_FAILED = "The backup was not restored; existing data was not changed."
_NEXT = "Start PADOS: pados up. To go back to what was used before: pados restore --switch-back"
_NEXT_OTHERS = ("The backup did not hold every database. The one that was missing is still the one that you used before; it is older than this "
                "version and was not changed. Bring it up to date first (this saves it before): pados update --migrate / "
                "有一個資料庫不在備份中，所以仍使用原本的那一個。它比這個版本舊，而且沒有被更動。請先更新它（更新前會自動備份）：pados update --migrate\n")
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
    what = restored.add_mutually_exclusive_group(required=True)
    what.add_argument("--from", dest="source", default=None, help="the backup")
    what.add_argument("--switch-back", action="store_true", help="use again what was used before --activate")
    restored.add_argument("--original", action="store_true", help="with --switch-back: what was used before the first --activate")
    restored.add_argument("--activate", action="store_true", help="use the restored copy; what was used before is kept")
    restored.add_argument("--suffix", default=None, help="databases are created as <name>_<suffix>")
    restored.add_argument("--files-to", default=None, help="a new directory for the stored files")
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


def _restore(args: argparse.Namespace, settings: Settings, suffix: str, files_to: Path) -> dict[str, Any]:
    source, tools = Path(args.source), backup.Tools(args.pg_bin)
    if backup_encrypted.is_encrypted(source):
        return backup_encrypted.restore(settings, source, _existing_key(args), suffix=suffix, files_to=files_to, tools=tools,
                                        to_activate=args.activate)
    return backup.restore(settings, source, suffix=suffix, files_to=files_to, tools=tools, to_activate=args.activate)


def run_restore(args: argparse.Namespace, settings_of: SettingsOf) -> dict[str, Any]:
    if not (args.activate or args.switch_back):
        if not args.suffix or not args.files_to:
            raise BackupError("RESTORE_TARGETS_REQUIRED")
        return _restore(args, settings_of(args), args.suffix, Path(args.files_to))
    if args.from_environment:  # a checkout has no configuration file that a command may change
        raise BackupError("INSTALLATION_REQUIRED")
    settings = settings_of(args)
    refuse_while_running(settings)
    home = resolve_home()
    if args.switch_back:
        return {**activation.switch_back(home, original=args.original), "next": "Start PADOS: pados up"}
    suffix, folder = activation.default_targets(home)
    result = _restore(args, settings, args.suffix or suffix, Path(args.files_to) if args.files_to else folder)
    schema = activation.prepare(settings, result["databases"])
    return {**result, **activation.activate(home, result["settings"]), "schema": schema,
            "checklist": checklist(read_config(config_file(home))),
            "next": (_NEXT_OTHERS if schema.endswith(activation.OTHERS_PENDING) else "") + _NEXT}
