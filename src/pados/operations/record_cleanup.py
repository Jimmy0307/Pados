# SPDX-License-Identifier: AGPL-3.0-only
"""Expired operational records that ``storage_cleanup`` does not reach: a view, and the deletion of one kind.

Three kinds are written in an installation and shorten themselves only when they are written again, so a part that was
turned off keeps its old records: the connection history, the last checks of compute nodes, and the Herdr telemetry, whose
store the command line adds (nothing else may import that optional part). Only
records past their retention window go, by the store that owns them or by ``pados.lifecycle.purge``. The command line also adds
the content of rejected results (``rejected_content``). Every other kind
is named with the reason why there is nothing to delete here. Evidence, receipts, approvals and audit are never touched.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.compute_node.registry import NodeRegistry
from pados.config import Settings
from pados.connectivity.config import ConnectivityConfig
from pados.connectivity.history import ConnectivityHistory
from pados.control.resource_summary import load_policy, storage_locations
from pados.install.home import optional_file
from pados.lifecycle.fswalk import FsPolicyError
from pados.lifecycle.purge import ItemStatus, PurgeError, PurgePlan, PurgeScope, apply_purge, plan_purge, scopes_from_locations
from pados.lifecycle.retention import CATALOG, DataKind, PurgeRule
from pados.logging_config import get_logger
from pados.operations.deletion_record import FILE, DeletionRecord, DeletionRecordError

_LOG = get_logger("pados.operations.records")
_CLEANUP = frozenset({DataKind.CACHE_ENTRY, DataKind.OPERATIONAL_LOG, DataKind.SANDBOX_WORKING_DATA, DataKind.TEMPORARY_UPLOAD,
                      DataKind.QUARANTINED_UPLOAD})
_EVIDENCE = frozenset({DataKind.CAPABILITY_STAGE_EVIDENCE})


class RecordsRefused(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class RecordStore:
    kind: DataKind
    place: Path
    expired: Callable[[], int]
    delete: Callable[[], int]
    recognized: Callable[[], bool] = lambda: True  # False: the file at that place was not written by this store


def _connectivity(settings: Settings) -> RecordStore | None:
    path = ConnectivityConfig.load(settings.connectivity_config).history_path if settings.connectivity_config else None
    if path is None:
        return None
    history = ConnectivityHistory(path)
    return RecordStore(DataKind.CONNECTIVITY_HISTORY, path, history.expired, history.prune, history.recognized)


def _node_checks(settings: Settings) -> RecordStore | None:
    if not settings.compute_nodes_config:
        return None
    root = NodeRegistry.load(settings.compute_nodes_config).state_dir / "probes"

    def _plan(now: datetime) -> PurgePlan:
        policy, status = load_policy(settings)
        if status.startswith("POLICY_INVALID"):
            raise RecordsRefused("STORAGE_POLICY_INVALID")
        scopes = [PurgeScope("node_checks", root, DataKind.MACHINE_CONNECTION_HISTORY)] if root.is_dir() else []
        return plan_purge(scopes, now=now, policy=policy.retention.policy(), protected=scopes_from_locations(storage_locations(settings))[1])

    def _delete() -> int:
        now = datetime.now(UTC)
        plan = _plan(now)
        done = apply_purge(plan, approved_plan_hash=plan.plan_hash, now=now)
        return sum(item.status is ItemStatus.DELETED for item in done.outcomes)

    return RecordStore(DataKind.MACHINE_CONNECTION_HISTORY, root, lambda: len(_plan(datetime.now(UTC)).items), _delete)


Stores = Mapping[DataKind, Callable[[Settings], RecordStore | None]]
STORES: Stores = {DataKind.CONNECTIVITY_HISTORY: _connectivity, DataKind.MACHINE_CONNECTION_HISTORY: _node_checks}


def _store(settings: Settings, kind: DataKind, stores: Stores) -> RecordStore | None:
    """The store of one kind, or None when that part is not set up. A broken configuration is refused, not guessed."""
    try:
        return stores[kind](settings)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise RecordsRefused("RECORDS_CONFIGURATION_INVALID") from error


def _expired(store: RecordStore) -> int:
    try:
        if not store.recognized():
            raise RecordsRefused("RECORDS_FILE_NOT_RECOGNIZED")
        return store.expired()
    except (PurgeError, FsPolicyError, OSError, ValueError) as error:
        raise RecordsRefused(getattr(error, "code", "RECORDS_UNREADABLE")) from error


def _row(settings: Settings, kind: DataKind, stores: Stores) -> dict[str, Any]:
    if kind not in stores:
        state = "EVIDENCE_IS_KEPT" if kind in _EVIDENCE else "STORAGE_CLEANUP" if kind in _CLEANUP else "NOT_WRITTEN_BY_PADOS"
        return {"kind": kind.value, "state": state, "place": None, "expired": 0}
    try:
        store = _store(settings, kind, stores)
        if store is None:
            return {"kind": kind.value, "state": "NOT_SET_UP", "place": None, "expired": 0}
        return {"kind": kind.value, "state": "HERE", "place": str(store.place), "expired": _expired(store)}
    except RecordsRefused as error:
        return {"kind": kind.value, "state": error.code, "place": None, "expired": 0}


def records_view(settings: Settings, stores: Stores = STORES) -> list[dict[str, Any]]:
    """Every kind a rule allows to delete, where it is, and how many records are past their window. Deletes nothing."""
    kinds = [kind for kind, policy in CATALOG.items() if policy.purge_rule is PurgeRule.DELETE_RECORD or kind in stores]
    return [_row(settings, kind, stores) for kind in sorted(kinds, key=lambda kind: (kind not in stores, kind.value))]


def preview(settings: Settings, name: str, stores: Stores = STORES) -> RecordStore:
    """The store of a kind that this module may shorten; anything else is refused by name."""
    kind = next((kind for kind in stores if kind.value == name), None)
    if kind is None:
        raise RecordsRefused("RECORDS_KIND_NOT_DELETABLE_HERE")
    store = _store(settings, kind, stores)
    if store is None:
        raise RecordsRefused("RECORDS_NOT_SET_UP")
    if not _expired(store):
        raise RecordsRefused("RECORDS_NOTHING_EXPIRED")
    return store


def deletions() -> DeletionRecord:
    return DeletionRecord(optional_file(FILE))


def delete(store: RecordStore, book: DeletionRecord | None = None) -> int:
    """Deletes the expired records. The book holds the start before the deletion and the result after it."""
    book, kind = book or deletions(), store.kind.value
    try:
        deletion_id = book.started(kind, _expired(store))
    except DeletionRecordError as error:
        raise RecordsRefused(error.code) from error
    try:
        removed = store.delete()
    except (RecordsRefused, PurgeError, FsPolicyError, OSError, ValueError) as error:
        code = str(getattr(error, "code", "RECORDS_UNREADABLE"))
        with suppress(DeletionRecordError):  # the start is on record, without a result
            book.failed(deletion_id, kind, code)
        raise RecordsRefused(code) from error
    try:
        book.completed(deletion_id, kind, removed)
    except DeletionRecordError as error:
        raise RecordsRefused("RECORDS_DELETED_WITHOUT_RESULT_ON_RECORD") from error
    _LOG.info("operations.records.deleted", kind=store.kind.value, records=removed)
    return removed
