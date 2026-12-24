# SPDX-License-Identifier: AGPL-3.0-only
"""In-app notifications of the Remote Console.

The feed is built from the current projection on every read, so a restart loses nothing and an actor sees only its own
projects and its own uploads. It is the one delivery PADOS performs. No push or e-mail sender exists: the metadata-only
push of ``NotificationCenter`` and its durable outbox are a tested contract for a later sender and are not started.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from pados.remote.notifications import Notification, NotificationCenter, NotificationKind
from pados.remote.staging import StagingState

MAX_NOTIFICATIONS = 50
EXTERNAL_DELIVERY = "NOT_AVAILABLE"
_RUN_KINDS = {
    "WAITING_APPROVAL": NotificationKind.APPROVAL_REQUIRED,
    "FAILED": NotificationKind.JOB_FAILED,
    "COMPLETED": NotificationKind.JOB_COMPLETED,
    "STOPPED": NotificationKind.JOB_STOPPED,
}


def _time(value: object) -> str:
    return value.astimezone(UTC).isoformat() if isinstance(value, datetime) else str(value or "")


def _from_runs(runs: Iterable[Mapping[str, Any]]) -> Iterable[Notification]:
    for run in runs:
        # A pause or a cancel is a person's own action, not news.
        kind = _RUN_KINDS.get(str(run.get("bucket"))) if run.get("status") != "PAUSED" else None
        if kind is not None:
            yield Notification(kind, str(run["project_id"]), str(run["run_id"]), {"title": run.get("goal")},
                               _time(run.get("finished_at") or run.get("started_at")))


def _from_uploads(uploads: Iterable[Mapping[str, Any]]) -> Iterable[Notification]:
    for upload in uploads:
        source = upload.get("source")
        if upload.get("state") == StagingState.QUARANTINED.value and isinstance(source, Mapping):
            yield Notification(NotificationKind.UPLOAD_QUARANTINED, str(upload["project_id"]), str(upload["staged_id"]),
                               {"title": source.get("original_name")}, _time(source.get("received_at")))


def notification_feed(runs: Iterable[Mapping[str, Any]], uploads: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Newest first. ``notification_id`` is stable, so a reader can tell what it has already shown."""
    center = NotificationCenter()
    found = sorted((*_from_runs(runs), *_from_uploads(uploads)), key=lambda item: item.created_at, reverse=True)
    for notification in found[:MAX_NOTIFICATIONS]:
        center.emit(notification)
    return {
        "notifications": [{**entry, "notification_id": item.notification_id}
                          for entry, item in zip(center.inbox, found, strict=False)],
        "not_listed": max(0, len(found) - MAX_NOTIFICATIONS),
        "external_delivery": EXTERNAL_DELIVERY,
    }
