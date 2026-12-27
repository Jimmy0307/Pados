# SPDX-License-Identifier: AGPL-3.0-only
"""``python -m pados.install <command>``: the machine interface the npm CLI shells out to.

Every command prints one JSON document on stdout. Failures print ``{"ok": false, "code": ..., "message": ...}``
and exit 2; tracebacks appear only with ``--debug`` or ``PADOS_DEBUG=1``.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import traceback
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from pados.install.home import HomeError, ensure_layout, resolve_home, storage_profile_file

EXIT_BLOCKED = 1
EXIT_ERROR = 2
# Mirrored by packages/cli/lib/commands/core.js. The rest of Core's command line needs a checkout or has its own command.
CORE_GROUPS = ("abilities", "ai", "connectivity", "context", "device", "exclusive", "external", "factory", "goal",
               "key", "knowledge", "language-server", "loop", "machine", "mcp", "memory", "model", "node", "project", "provider-key",
               "remote", "research", "runtime", "schedule", "secret", "skill", "worker")


class InstallCommandError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n")


def _home(value: str | None) -> Path:
    environ = dict(os.environ)
    if value:
        environ["PADOS_HOME"] = value
    home = resolve_home(environ)
    from pados.install import data_place  # every command comes through here
    from pados.install.local_postgres import PostgresError

    try:
        data_place.check(home)
    except PostgresError as exc:
        raise InstallCommandError(exc.code, data_place.MESSAGES.get(exc.code, "The data folder is not usable.")) from None
    return home


def _bootstrapped(args: argparse.Namespace) -> tuple[Path, Any]:
    from pados.config import get_settings
    from pados.install.envfile import ConfigFileError, bootstrap

    home = _home(args.home)
    try:
        bootstrap(home)
    except ConfigFileError as exc:
        raise InstallCommandError(exc.code, "PADOS configuration is missing or invalid; run `pados init`.") from exc
    return home, get_settings()


def cmd_doctor(args: argparse.Namespace) -> int:
    from pados.config import get_settings
    from pados.install import doctor
    from pados.install.envfile import ConfigFileError, bootstrap

    home = _home(args.home)
    try:
        bootstrap(home)
    except ConfigFileError:
        get_settings.cache_clear()
    report = doctor.run(home, include_device=not args.no_device)
    _emit(report)
    return EXIT_BLOCKED if report["status"] == "BLOCKED" else 0


def cmd_migrate(args: argparse.Namespace) -> int:
    from pados.install import data_work, database
    from pados.install.backup_errors import BackupError

    home, settings = _bootstrapped(args)
    if args.check:
        return _migrate(args, settings)
    try:
        with data_work.changing(home):
            data_work.settle(settings, [lane.database for lane in database.managed_lanes(settings)])
            return _migrate(args, settings)
    except BackupError as exc:
        raise InstallCommandError(exc.code, "Another PADOS command works on the databases.") from None


def _migrate(args: argparse.Namespace, settings: Any) -> int:
    from pados.install import database

    created: list[str] = []
    if args.create_databases:
        before = database.check(settings)
        if before.get("error"):
            raise InstallCommandError(str(before["error"]), "Database driver or targets are not usable.")
        if any(lane["state"] == database.LaneState.UNREACHABLE.value for lane in before["lanes"]):
            raise InstallCommandError("DATABASE_UNREACHABLE", "PostgreSQL is not reachable.")
        created = database.create_missing_databases(settings)
    result = database.check(settings) if args.check else database.upgrade(settings)
    result["created_databases"] = created
    _emit(result)
    return 0 if result["status"] == "CURRENT" or (args.check and result["status"] == "UPGRADE_REQUIRED") \
        else EXIT_BLOCKED


def cmd_storage_profile(args: argparse.Namespace) -> int:
    from pados.install.storage_profile import StorageMode, write_profile

    home = _home(args.home)
    ensure_layout(home)
    try:
        mode = StorageMode(args.mode)
    except ValueError as exc:
        raise InstallCommandError("STORAGE_MODE_INVALID", "Storage mode must be LIGHTWEIGHT, STANDARD or "
                                  "FULL_LOCAL.") from exc
    document = write_profile(storage_profile_file(home), mode, min_free_bytes=args.min_free_bytes)
    _emit({"ok": True, "path": str(storage_profile_file(home)), "profile": document})
    return 0


def cmd_private_folders(args: argparse.Namespace) -> int:
    """Before a setup or an update goes on: folders that a run with administrator rights left without a right of the account."""
    from pados.identity.private_folders import FolderOfAdministrators
    from pados.install.desktop_data import open_folders

    closed = open_folders(_home(args.home))
    if closed:
        raise InstallCommandError(FolderOfAdministrators.code, "This account cannot open: " + ", ".join(map(str, closed[:5])))
    _emit({"ok": True})
    return 0


def cmd_validate_config(args: argparse.Namespace) -> int:
    from pados.install.doctor import check_configuration
    from pados.install.envfile import ConfigFileError, bootstrap

    home = _home(args.home)
    try:
        bootstrap(home)
    except ConfigFileError as exc:
        raise InstallCommandError(exc.code, str(exc)) from exc
    item, _ = check_configuration(home)
    _emit({"ok": item["status"] != "BLOCKED", "configuration": item})
    return EXIT_BLOCKED if item["status"] == "BLOCKED" else 0


def cmd_serve(args: argparse.Namespace) -> int:
    from pados.install import control_token
    from pados.install.envfile import ConfigFileError
    from pados.install.serve import run

    with contextlib.suppress(ConfigFileError):  # the next line says what is wrong with the file
        control_token.heal(_home(args.home))
    home, _ = _bootstrapped(args)
    run(args.instance_id, home)
    return 0


def _backup_settings(args: argparse.Namespace) -> Any:
    from pados.config import get_settings

    return get_settings() if args.from_environment else _bootstrapped(args)[1]


def cmd_backup(args: argparse.Namespace) -> int:
    from pados.install import backup_cli

    try:
        _emit({"ok": True, **backup_cli.run_backup(args, _backup_settings)})
        return 0
    except backup_cli.BackupError as exc:
        raise InstallCommandError(exc.code, backup_cli.message(exc.code, backup_cli.BACKUP_FAILED)) from None


def cmd_restore(args: argparse.Namespace) -> int:
    from pados.install import backup_cli, data_work

    try:
        with contextlib.nullcontext() if args.from_environment else data_work.changing(_home(args.home)):
            _emit({"ok": True, **backup_cli.run_restore(args, _backup_settings)})
        return 0
    except backup_cli.BackupError as exc:
        raise InstallCommandError(exc.code, backup_cli.message(exc.code, backup_cli.RESTORE_FAILED)) from None


def cmd_update_data(args: argparse.Namespace) -> int:
    from pados.install import data_work, database, update_safety
    from pados.install.backup_errors import BackupError

    home, settings = _bootstrapped(args)
    try:
        with data_work.changing(home):
            data_work.settle(settings, [lane.database for lane in database.managed_lanes(settings)])
            if args.action == "save":
                result = update_safety.save(settings, home, args.version)
            elif args.action == "check":
                result = update_safety.check(settings, Path(args.backup))
            elif args.action == "undo":
                result = update_safety.undo(settings, home, Path(args.backup))
            else:
                result = update_safety.recover(settings, home, Path(args.backup) if args.backup else None)
        _emit({"ok": True, **result})
        return 0
    except BackupError as exc:
        raise InstallCommandError(exc.code, "This step was not finished. It can be repeated.") from None


def cmd_control_token(args: argparse.Namespace) -> int:
    from pados.enterprise.key_store import KeyStoreError
    from pados.install import control_token

    try:
        _emit({"ok": True, "store": control_token.rotate(_bootstrapped(args)[0])})
        return 0
    except KeyStoreError as exc:
        raise InstallCommandError(exc.code, "The control token could not be stored.") from None


def cmd_storage(args: argparse.Namespace) -> int:
    from pados.install.backup_errors import KEY_MESSAGES, BackupError
    from pados.operations import backup_sets, storage_cleanup

    settings = _bootstrapped(args)[1]
    try:
        if args.action == "cleanup":
            result = (storage_cleanup.apply(settings, plan_hash=args.confirm, generated_at=args.at)
                      if args.confirm or args.at else storage_cleanup.preview(settings))
        else:
            result = (backup_sets.apply_move(settings, args.name, plan_hash=args.confirm) if args.confirm
                      else backup_sets.plan_move(settings, args.name))
    except (BackupError, storage_cleanup.CleanupRefused) as exc:
        said = KEY_MESSAGES.get(exc.code, "see docs/operations/OPERATIONS_GUIDE.md.")
        raise InstallCommandError(exc.code, f"Nothing was deleted; {said}") from None
    _emit({"ok": True, **result})
    return 0


def _say(word: str) -> None:
    sys.stdout.write(word + "\n")
    sys.stdout.flush()


def cmd_postgres(args: argparse.Namespace) -> int:
    from pados.install import postgres_cli

    try:
        if args.action == "stop" and args.when_told:
            answer = postgres_cli.stop_when_told(_home(args.home), _say, lambda: sys.stdin.readline().strip(), args.user)
        else:
            answer = postgres_cli.run(args.action, _home(args.home), args.user)
        _emit({"ok": True, **answer})
        return 0
    except (postgres_cli.PostgresError, postgres_cli.KeyStoreError) as exc:
        raise InstallCommandError(exc.code, postgres_cli.message(exc)) from None


def cmd_place(args: argparse.Namespace) -> int:
    """For the ``pados`` command, before it opens anything in ``PADOS-Data``. ``--claim``: the first setup takes an empty one."""
    from pados.install import data_place

    home = _home(args.home)
    place = data_place.judge(home)
    if args.claim and place is data_place.Place.EMPTY:
        with data_place.one_at_a_time(home):
            place = data_place.take_empty(home)
    _emit({"ok": True, "place": place.value})
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    from pados.install.database import app_root
    from pados.versions import version_report

    manifest_path = app_root() / "runtime-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
    _emit({"ok": True, "versions": version_report(), "runtime_manifest": manifest})
    return 0


def run_core(argv: Sequence[str]) -> int:
    """``core --home HOME <group> ...``: a command of PADOS itself, with this installation's configuration.

    It talks to the person at the terminal directly, so its output is not the one JSON document of the other commands."""
    from pados.install.envfile import ConfigFileError, bootstrap

    if len(argv) < 3 or argv[0] != "--home" or argv[2] not in CORE_GROUPS:
        raise InstallCommandError("USAGE", "Usage: core --home HOME <group> ...")
    try:
        bootstrap(_home(argv[1]))
    except ConfigFileError as exc:
        raise InstallCommandError(exc.code, "PADOS configuration is missing or invalid; run `pados init`.") from exc
    from pados.cli.main import app

    app(args=list(argv[2:]), prog_name="pados")
    return 0  # Typer ends the process itself


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m pados.install", description=__doc__.splitlines()[0])
    parser.add_argument("--debug", action="store_true", help="show tracebacks")
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name: str, handler: Callable[[argparse.Namespace], int]) -> argparse.ArgumentParser:
        item = sub.add_parser(name)
        item.add_argument("--home", default=None, help="PADOS_HOME (defaults to the platform location)")
        item.set_defaults(handler=handler)
        return item

    doctor = command("doctor", cmd_doctor)
    doctor.add_argument("--no-device", action="store_true", help="skip device and runtime probes")
    migrate = command("migrate", cmd_migrate)
    migrate.add_argument("--check", action="store_true", help="report compatibility only")
    migrate.add_argument("--create-databases", action="store_true", help="create missing lane databases")
    storage = command("storage-profile", cmd_storage_profile)
    storage.add_argument("--mode", required=True)
    storage.add_argument("--min-free-bytes", type=int, default=None)
    command("validate-config", cmd_validate_config)
    command("private-folders", cmd_private_folders)
    serve = command("serve", cmd_serve)
    serve.add_argument("--instance-id", required=True)
    command("version", cmd_version)
    place = command("place", cmd_place)
    place.add_argument("--claim", action="store_true", help="take an empty folder for the first setup")
    server = command("postgres", cmd_postgres)
    server.add_argument("action", choices=("create", "start", "stop", "status"))
    server.add_argument("--user", type=int, default=None, help="start, stop: the process id that needs the server meanwhile; "
                        "with --when-told: that of the API, which ends")
    server.add_argument("--when-told", action="store_true", help="stop: say READY, wait for the word go, and let nothing begin until then")
    command("control-token", cmd_control_token)
    data = command("update-data", cmd_update_data)
    data.add_argument("action", choices=("save", "check", "undo", "recover"))
    data.add_argument("--version", default="unknown", help="save: the version in use until now")
    data.add_argument("--backup", default="", help="undo, recover: the backup that save made")
    space = command("storage", cmd_storage)
    space.add_argument("action", choices=("cleanup", "move-backup"))
    space.add_argument("--name", default="")
    space.add_argument("--confirm", default="", help="the plan hash of the preview")
    space.add_argument("--at", default="", help="the time of the preview")
    from pados.install.backup_cli import add_arguments

    add_arguments(command("backup", cmd_backup), command("restore", cmd_restore))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    given = list(sys.argv[1:] if argv is None else argv)
    debug = os.environ.get("PADOS_DEBUG", "") not in {"", "0", "false"}
    try:
        if given[:1] == ["core"]:
            return run_core(given[1:])
        args = build_parser().parse_args(given)
        debug = debug or bool(args.debug)
        return int(args.handler(args))
    except InstallCommandError as exc:
        _emit({"ok": False, "code": exc.code, "message": str(exc)})
    except HomeError as exc:
        _emit({"ok": False, "code": exc.code, "message": "PADOS_HOME is not usable."})
    except Exception as exc:  # noqa: BLE001 - the boundary turns every failure into a coded result
        _emit({"ok": False, "code": "INTERNAL_ERROR", "message": type(exc).__name__})
        if debug:
            from pados.operability.redaction import redact_text

            sys.stderr.write(redact_text(traceback.format_exc()))
    return EXIT_ERROR
