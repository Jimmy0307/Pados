# SPDX-License-Identifier: AGPL-3.0-only
"""Cleanup of the files PADOS owns and can do without: a preview, then a confirmation bound to that preview.

This is the operator's entry to ``pados.lifecycle.purge``. Four classes can be removed, and only after their retention
window: runtime logs (R1), the rebuildable cache, restore scripts that an interrupted restore left in the temporary
directory (R0), and files uploaded through Remote Operations (R0, or R1 while in quarantine), a whole record at a time.
In the log directory only names that PADOS writes are considered, because the owner may point it at a
shared place, and the newest file of every running component stays. Evidence, artifacts, project documents, backups,
decisions, audit records and research material are never in a plan.

Nothing is stored between preview and confirmation. A plan is a function of the files and of one point in time, so the
confirmation names that time and the plan's hash; PADOS plans again for the same time and deletes only when it gets the
same hash. A file that appeared, changed or went away in between changes the hash and nothing is deleted.
"""
from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pados.config import Settings
from pados.control.resource_summary import load_policy, runtime_root, storage_locations
from pados.install import backup
from pados.install.backup_targets import SCRIPT, SCRIPT_PREFIX, drop_mark, is_own_scratch
from pados.install.database import app_root
from pados.install.home import installed_home
from pados.lifecycle.accounting import PurgeUnit
from pados.lifecycle.fswalk import FsPolicyError
from pados.lifecycle.purge import (
    ItemStatus,
    PurgeError,
    PurgeItem,
    PurgePlan,
    PurgeScope,
    apply_purge,
    plan_purge,
    scopes_from_locations,
)
from pados.lifecycle.retention import DataKind
from pados.logging_config import get_logger
from pados.operability.log_settings import log_policy, old_logs
from pados.operability.logfiles import segments

SCHEMA = "pados.operations.storage-cleanup.v1"
PLAN_LIFETIME = timedelta(minutes=15)
_LISTED = 200
_LOGS, _CACHE, _RESTORE = "runtime_logs", "runtime_cache", "restore_leftovers"
_UPLOADS = "remote_staging"  # the location id of pados.lifecycle.accounting
_LOG = get_logger("pados.operations.storage")


class CleanupRefused(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _restore_leftovers() -> Iterable[Path]:
    """Folders with the mark of a restore, and empty ones. ``pados doctor`` names the others; whose they are is not known."""
    root = Path(tempfile.gettempdir())
    return sorted(path for path in root.glob(f"{SCRIPT_PREFIX}*")
                  if path.is_dir() and not backup.is_link(path) and (is_own_scratch(path) or _is_empty(path)))


def _is_empty(path: Path) -> bool:
    try:
        return not os.listdir(path)
    except OSError:  # of another account
        return False


def _cache_folders(settings: Settings) -> list[Path]:
    """``cache`` beside the artifacts is ours only where PADOS chose that place: ``data`` of the installation, or ``runtime`` of the
    checkout. Beside a folder that the owner named it can be of anybody, whatever the folder is called."""
    root, home = runtime_root(settings), installed_home()
    ours = (home / "data" if home is not None else app_root() / "runtime").resolve()
    return [root / "cache"] if root == ours else []


def _scopes(settings: Settings) -> tuple[list[PurgeScope], list[Path]]:
    owned, protected = scopes_from_locations(storage_locations(settings))
    scopes = [PurgeScope(_LOGS, log_policy(settings).directory, DataKind.OPERATIONAL_LOG)]
    scopes += [PurgeScope(_CACHE, path, DataKind.CACHE_ENTRY) for path in _cache_folders(settings)]
    scopes += [PurgeScope(f"{_RESTORE}_{number}", path, DataKind.SANDBOX_WORKING_DATA)
               for number, path in enumerate(_restore_leftovers())]
    scopes += [scope for scope in owned if scope.scope_id == _UPLOADS and scope.unit is PurgeUnit.STAGED_RECORD]
    return [scope for scope in scopes if scope.root.is_dir()], protected


def _removable_logs(settings: Settings) -> frozenset[str]:
    """Closed segments and the files of earlier versions; the segment a component writes to now is not among them."""
    closed: dict[str, list[str]] = {}
    for segment in segments(log_policy(settings).directory):
        closed.setdefault(segment.component, []).append(segment.path.name)
    return frozenset([name for names in closed.values() for name in names[:-1]]
                     + [path.name for path in old_logs(settings)])


def _plan(settings: Settings, moment: datetime) -> PurgePlan:
    policy, status = load_policy(settings)
    if status.startswith("POLICY_INVALID"):
        raise CleanupRefused("STORAGE_POLICY_INVALID")
    scopes, protected = _scopes(settings)
    try:
        plan = plan_purge(scopes, now=moment, policy=policy.retention.policy(), protected=protected)
    except (PurgeError, FsPolicyError) as error:
        # For example a cache directory inside a project folder: PADOS does not decide which one is meant.
        raise CleanupRefused(getattr(error, "code", "STORAGE_CLEANUP_REFUSED")) from error
    except OSError as error:
        raise CleanupRefused("STORAGE_CLEANUP_UNREADABLE") from error
    logs = _removable_logs(settings)
    kept = tuple(item for item in plan.items if (item.scope_id != _LOGS or item.relpath in logs)
                 and (_class_of(item) != _RESTORE or item.relpath == SCRIPT))
    own = replace(plan, items=kept)
    return replace(own, plan_hash=own.compute_hash())


def _class_of(item: PurgeItem) -> str:
    return _class_of_scope(item.scope_id)


def preview(settings: Settings, *, now: datetime | None = None) -> dict[str, Any]:
    """What a cleanup would delete now. It deletes nothing."""
    moment = now or datetime.now(UTC)
    plan = _plan(settings, moment)
    classes: dict[str, dict[str, Any]] = {
        name: {"class": name, "items": 0, "bytes": 0} for name in (_LOGS, _CACHE, _RESTORE, _UPLOADS)}
    for item in plan.items:
        row = classes[_class_of(item)]
        row["items"], row["bytes"] = row["items"] + 1, row["bytes"] + item.size_bytes
    return {
        "schema": SCHEMA, "generated_at": plan.generated_at, "plan_hash": plan.plan_hash,
        "expires_at": (moment + PLAN_LIFETIME).isoformat(),
        "items": len(plan.items), "bytes": sum(item.size_bytes for item in plan.items), "truncated": plan.truncated,
        "windows_seconds": {"r0": plan.r0_seconds, "r1": plan.r1_seconds}, "classes": list(classes.values()),
        "files": [{"class": _class_of(item), "name": item.relpath, "bytes": item.size_bytes,
                   "age_seconds": item.age_seconds} for item in plan.items[:_LISTED]],
        "files_not_listed": max(0, len(plan.items) - _LISTED),
        "never": ["EVIDENCE", "ARTIFACTS", "PROJECT_DOCUMENTS", "BACKUPS", "DECISIONS", "AUDIT_RECORDS", "RESEARCH"],
    }


def _moment(generated_at: str, now: datetime) -> datetime:
    try:
        moment = datetime.fromisoformat(generated_at)
    except ValueError as error:
        raise CleanupRefused("STORAGE_PLAN_TIME_INVALID") from error
    if moment.tzinfo is None or not timedelta(0) <= now - moment <= PLAN_LIFETIME:
        raise CleanupRefused("STORAGE_PLAN_EXPIRED")
    return moment


def _planned_folders(plan: PurgePlan, now: datetime) -> dict[Path, os.stat_result]:
    """The restore folders of the confirmed plan that will be empty: those with files in it, and old empty ones.

    A younger empty folder belongs to a restore that runs now. The stat result tells the folder from a later one."""
    with_files, folders = {item.scope_id for item in plan.items}, {}
    for scope in plan.scopes:
        if not scope.scope_id.startswith(_RESTORE):
            continue
        try:
            info = os.lstat(scope.root)
        except OSError:
            continue
        if scope.scope_id in with_files or now.timestamp() - info.st_mtime > plan.r0_seconds:
            folders[scope.root] = info
    return folders


def _remove_folders(folders: dict[Path, os.stat_result]) -> None:
    for path, info in folders.items():
        try:
            if os.path.samestat(os.lstat(path), info):
                drop_mark(path)
                path.rmdir()  # only an empty directory goes
        except OSError:
            continue


def apply(settings: Settings, *, plan_hash: str, generated_at: str, now: datetime | None = None) -> dict[str, Any]:
    """Delete exactly what the confirmed preview listed; every file is checked again before it goes."""
    current = now or datetime.now(UTC)
    plan = _plan(settings, _moment(generated_at, current))
    folders = _planned_folders(plan, current)
    try:
        result = apply_purge(plan, approved_plan_hash=plan_hash, now=current)
    except PurgeError as error:
        raise CleanupRefused("STORAGE_PLAN_CHANGED" if error.code == "PLAN_HASH_NOT_APPROVED" else error.code) from error
    _remove_folders(folders)
    statuses: dict[str, int] = {}
    for outcome in result.outcomes:
        statuses[outcome.status.value] = statuses.get(outcome.status.value, 0) + 1
    deleted = statuses.get(ItemStatus.DELETED.value, 0)
    _LOG.info("operations.storage.cleaned", plan_hash=plan.plan_hash, deleted=deleted, bytes_freed=result.bytes_freed,
              kept=len(result.outcomes) - deleted)
    return {"schema": SCHEMA, "plan_hash": plan.plan_hash, "applied_at": result.applied_at, "deleted": deleted,
            "bytes_freed": result.bytes_freed, "outcomes": statuses,
            "not_deleted": [{"class": _class_of_scope(o.scope_id), "name": o.relpath, "status": o.status.value}
                            for o in result.outcomes if o.status is not ItemStatus.DELETED][:_LISTED]}


def _class_of_scope(scope_id: str) -> str:
    return _RESTORE if scope_id.startswith(_RESTORE) else scope_id
