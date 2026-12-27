# SPDX-License-Identifier: AGPL-3.0-only
"""What an interruption left behind: the part of ``pados doctor`` that an operator needs after a crash.

Every finding names one state, one code and one next step, and ``docs/operations/RECOVERY_RUNBOOKS.md`` has a section per
code. The checks only read. In particular, an unfinished restore is named and never dropped here, because doctor cannot
know whether the restore still runs.
"""
from __future__ import annotations

import contextlib
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from pados.config import Settings, artifact_root
from pados.install import backup, backup_targets, database
from pados.install.backup_errors import BackupError

MIN_FREE_BYTES = 64 * 1024 * 1024
_SPOOL_WARN_FRACTION = 0.5
_REJECTED_SHOWN = 10


def _finding(area: str, level: str, code: str, summary: str, action: str | None = None,
             **details: Any) -> dict[str, Any]:
    from pados.install.doctor import Level, finding

    return finding(area, Level(level), code, summary, action, **details)


def _volumes(home: Path, settings: Settings) -> dict[str, Path]:
    from pados.operability.log_settings import log_policy
    from pados.operations.backup_sets import backup_root

    return {"home": home, "artifacts": artifact_root(settings), "logs": log_policy(settings).directory,
            "backups": backup_root(settings), "temporary": Path(tempfile.gettempdir()),
            "identity": Path(settings.identity_store_dir).expanduser()}


def check_disk_space(home: Path, settings: Settings) -> dict[str, Any]:
    """Every volume PADOS writes to; the storage budget looks only at the one of PADOS_HOME."""
    free: dict[str, int] = {}
    for name, path in _volumes(home, settings).items():
        existing = next((candidate for candidate in (path, *path.parents) if candidate.exists()), None)
        if existing is not None:
            free[name] = shutil.disk_usage(existing).free
    full = sorted(name for name, amount in free.items() if amount < MIN_FREE_BYTES)
    if full:
        return _finding("disk_space", "BLOCKED", "DISK_FULL", f"Almost no space is left for: {', '.join(full)}.",
                        "free space first (pados storage cleanup shows what PADOS can delete), then: pados doctor",
                        free_bytes=free)
    return _finding("disk_space", "PASS", "DISK_SPACE_OK", "Every volume PADOS writes to has space.", free_bytes=free)


def check_interrupted_update(home: Path, database_report: dict[str, Any] | None) -> dict[str, Any]:
    partial = sorted(path.name for path in (home / "runtime").glob("*.partial-*"))
    lanes = {lane["lane"]: lane["state"] for lane in (database_report or {}).get("lanes", [])}
    states = set(lanes.values())
    done, open_ = database.LaneState.CURRENT.value, database.LaneState.UPGRADE_AVAILABLE.value
    if done in states and open_ in states:
        return _finding("interrupted_update", "BLOCKED", "MIGRATION_INTERRUPTED",
                        "One database is migrated and another is not: an update stopped between them.",
                        "pados update --migrate (it continues; a finished migration is not repeated)", lanes=lanes)
    if partial:
        return _finding("interrupted_update", "WARNING", "UPDATE_INTERRUPTED",
                        "An update stopped while it copied a runtime. The version in use is not affected.",
                        "run pados update again, then delete the partial copies below PADOS_HOME/runtime", partial=partial)
    earlier = sorted(path.name for path in (home / "runtime").glob("*.replaced-*"))
    if earlier:
        return _finding("interrupted_update", "PASS", "NO_INTERRUPTED_UPDATE",
                        "No update stopped halfway. PADOS_HOME/runtime has earlier copies of the program from before a repair. PADOS does not "
                        "use them. You may delete them by hand; only `pados uninstall --apply` removes them, together with the program.", earlier_copies=earlier)
    return _finding("interrupted_update", "PASS", "NO_INTERRUPTED_UPDATE", "No update stopped halfway.")


def _unfinished_databases(settings: Settings) -> list[str]:
    names = backup_targets.query(settings, "postgres", (
        "SELECT datname FROM pg_database WHERE shobj_description(oid, 'pg_database') = "
        f"'{backup_targets.UNFINISHED}' ORDER BY datname"))
    return [str(name) for name in names]


def _restore_folders() -> list[Path]:
    """Not a link: a restore makes none, and what lies behind it is nobody's business here."""
    return sorted(path for path in Path(tempfile.gettempdir()).glob(f"{backup_targets.SCRIPT_PREFIX}*") if not backup.is_link(path))


def _is_filled_folder(path: Path) -> bool:
    try:
        return path.is_dir() and any(path.iterdir())
    except OSError:  # of another account
        return False


def check_unproven_restores() -> list[dict[str, Any]]:
    """Folders named like the one of a restore, without its mark: of an earlier version, or of a person. Never an advice to delete."""
    folders = [path for path in _restore_folders() if not backup_targets.is_own_scratch(path) and _is_filled_folder(path)]
    if not folders:
        return []
    readable = any((path / backup_targets.SCRIPT).is_file() for path in folders)
    return [_finding("restore_leftovers", "WARNING" if readable else "PASS", "RESTORE_LEFTOVERS_NAMED",
                     "The folder for temporary files has folders named like those of a restore. PADOS cannot prove that a restore made them. "
                     f"One of an earlier PADOS can hold a readable copy of a database ({backup_targets.SCRIPT}).",
                     "look into each one; delete it by hand only if it holds nothing of yours and no restore runs", folders=[str(path) for path in folders])]


def check_unproven_clusters(home: Path) -> list[dict[str, Any]]:
    from pados.install.local_postgres import unproven_staging

    folders = unproven_staging(home)
    return [_finding("postgres_leftovers", "PASS", "POSTGRES_LEFTOVERS_NAMED",
                     "PADOS_HOME/data/postgres has folders or files named like those of a database setup that did not finish. PADOS cannot prove "
                     "that, so it neither stops a server in them nor deletes them. Look into them first; you may delete them by hand if they "
                     "hold nothing of yours. If Windows says that a file is in use, restart the computer first.", folders=folders)] if folders else []


def check_interrupted_restore(settings: Settings, *, reachable: bool) -> dict[str, Any]:
    from pados.operations.backup_sets import backup_root, list_sets

    try:
        databases = _unfinished_databases(settings) if reachable else []
    except BackupError:
        databases = []
    now, scripts = time.time(), []
    for path in filter(backup_targets.is_own_scratch, _restore_folders()):
        try:
            scripts.append({"path": str(path), "age_minutes": int((now - path.stat().st_mtime) // 60)})
        except OSError:
            continue
    if databases or scripts:
        # A leftover script is a readable copy of a database, so it comes before the databases in the advice.
        return _finding("interrupted_restore", "WARNING", "RESTORE_INTERRUPTED",
                        "A restore did not finish, or it still runs. Your own databases were not touched.",
                        "when no restore runs: delete the listed temporary folders (they hold readable data), drop the "
                        "listed databases (dropdb NAME), and restore again", databases=databases, temporary=scripts)
    roots = [backup_root(settings)]
    if settings.cold_storage_root:
        roots.append(Path(settings.cold_storage_root).expanduser().resolve())
    unfinished = [str(root / name) for root in roots for name in list_sets(root)["unfinished"]]
    if unfinished:
        return _finding("interrupted_restore", "WARNING", "BACKUP_INTERRUPTED", "A backup did not finish, or it still runs.",
                        "when no backup runs: delete the listed files and make a new backup", files=unfinished)
    summary = "No restore or backup stopped halfway." if reachable else "Restores cannot be checked without the database."
    return _finding("interrupted_restore", "PASS" if reachable else "WARNING",
                    "NO_INTERRUPTED_RESTORE" if reachable else "NOT_ASSESSED", summary)


def check_undo_copies(home: Path, settings: Settings, *, reachable: bool) -> dict[str, Any]:
    from pados.install.update_safety import undo_databases, undo_folders

    folders, databases = undo_folders(home), None
    with contextlib.suppress(BackupError):
        databases = undo_databases(settings, home) if reachable else None
    if folders or databases:
        unknown = " The database could not be asked, so there can be more." if databases is None else ""
        return _finding("undo_copies", "PASS", "UNDO_COPIES_NAMED",
                        "Some databases or folders are named like copies that an earlier PADOS made while it took an update back. PADOS cannot "
                        "prove that, so it does not delete them. Look into them first; you may delete them by hand if you do not need them."
                        + unknown, databases=databases, folders=folders)
    if databases is None:
        return _finding("undo_copies", "WARNING", "NOT_ASSESSED", "Copies of an earlier way back cannot be checked without the database.")
    return _finding("undo_copies", "PASS", "NO_UNDO_COPIES", "No copies of an earlier way back were found.")


def check_configured_files(settings: Settings) -> dict[str, Any]:
    """The optional files the configuration names, and the identity store: does each one still load?"""
    from pados.control.resource_summary import load_policy
    from pados.identity.errors import IdentityError
    from pados.identity.sessions import IdentityService
    from pados.operability.health import CheckStatus
    from pados.operations.optional_health import optional_configuration_checks

    broken = {check.name: str(check.reason) for check in optional_configuration_checks(settings)
              if check.status not in {CheckStatus.OK, CheckStatus.NOT_CONFIGURED}}
    if load_policy(settings)[1].startswith("POLICY_INVALID"):
        broken["storage_policy"] = "STORAGE_POLICY_INVALID"
    store = Path(settings.identity_store_dir).expanduser()
    if settings.identity_sessions_enabled and store.exists():
        try:
            IdentityService(settings).store.load()
        except IdentityError as error:
            return _finding("configured_files", "BLOCKED", "IDENTITY_STORE_DAMAGED",
                            "The list of paired devices cannot be read, so no browser can sign in.",
                            "keep a copy of the file, restore it from a backup, or remove it and pair again",
                            identity_store=str(getattr(error, "code", "UNREADABLE")), others=broken)
    if broken:
        return _finding("configured_files", "WARNING", "CONFIGURED_FILE_DAMAGED",
                        f"PADOS runs without: {', '.join(sorted(broken))}.",
                        "repair the file that the setting names, or empty the setting", files=broken)
    return _finding("configured_files", "PASS", "CONFIGURED_FILES_OK", "Every configured file loads.")


def check_identity_audit(settings: Settings) -> dict[str, Any]:
    from pados.identity.audit import SPOOL_BYTES, Spool

    spool = Spool(Path(settings.identity_store_dir).expanduser().resolve())
    waiting = spool.pending_bytes()
    rejected = sorted(path.name for path in spool.directory.glob("*.rejected")) if spool.directory.is_dir() else []
    if rejected:
        return _finding("identity_audit", "WARNING", "IDENTITY_AUDIT_BATCH_REJECTED",
                        "Identity events on disk were refused by the database. They were probably changed on disk.",
                        "read them, keep them with your security notes, then move them out of the folder",
                        folder=str(spool.directory), files=rejected[:_REJECTED_SHOWN], count=len(rejected))
    if waiting > SPOOL_BYTES * _SPOOL_WARN_FRACTION:
        return _finding("identity_audit", "WARNING", "IDENTITY_AUDIT_WAITS",
                        "Many identity events wait on disk. When the space for them is used up, new sign-ins are refused.",
                        "start the database and PADOS; the events are then stored by themselves", waiting_bytes=waiting,
                        limit_bytes=SPOOL_BYTES)
    return _finding("identity_audit", "PASS", "IDENTITY_AUDIT_OK", "Identity events are stored.", waiting_bytes=waiting)


def check_recovery(home: Path, settings: Settings, database_report: dict[str, Any]) -> list[dict[str, Any]]:
    states = {lane["state"] for lane in database_report.get("lanes", [])}
    away = {database.LaneState.UNREACHABLE.value, database.LaneState.AUTHENTICATION_FAILED.value}
    reachable = bool(states) and not states & away
    return [check_disk_space(home, settings), check_interrupted_update(home, database_report),
            check_interrupted_restore(settings, reachable=reachable), check_undo_copies(home, settings, reachable=reachable),
            *check_unproven_restores(), *check_unproven_clusters(home), check_configured_files(settings), check_identity_audit(settings)]
