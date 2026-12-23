from __future__ import annotations

from pathlib import Path
from typing import Any

from pados.remote.notifications import (
    PUSH_ALLOWED_KEYS,
    Notification,
    NotificationCenter,
    NotificationKind,
)


def test_push_carries_metadata_only() -> None:
    sent: list[dict[str, Any]] = []
    center = NotificationCenter(push=sent.append)
    center.emit(Notification(NotificationKind.APPROVAL_REQUIRED, "proj-secret-name", "run-123",
                             detail={"goal": "Refactor the payroll module"}))
    assert set(sent[0]) <= PUSH_ALLOWED_KEYS
    flat = repr(sent[0])
    for leaked in ("proj-secret-name", "run-123", "payroll"):
        assert leaked not in flat
    assert center.inbox[0]["detail"]["goal"] == "Refactor the payroll module"


def test_in_app_only_without_push_provider() -> None:
    center = NotificationCenter()
    center.emit(Notification(NotificationKind.JOB_FAILED, "p", "r"))
    assert len(center.inbox) == 1


def test_the_console_feed_shows_only_the_actors_own_projects_and_uploads(tmp_path: Path) -> None:
    from tests.remote.remote_slice_support import PROJECT, build_slice

    remote = build_slice(tmp_path)
    remote.human_gated_run()
    staged = remote.client.post(
        "/remote/v1/uploads", headers=remote.owner_headers, content=b"MZ",
        params={"project_id": PROJECT, "name": "tool.exe", "classification": "internal"}).json()
    assert remote.client.get("/remote/v1/notifications").status_code == 401

    feed = remote.client.get("/remote/v1/notifications", headers=remote.owner_headers).json()
    kinds = {item["kind"]: item for item in feed["notifications"]}
    assert set(kinds) == {"APPROVAL_REQUIRED", "UPLOAD_QUARANTINED"}
    assert kinds["UPLOAD_QUARANTINED"]["subject_id"] == staged["staged_id"]
    assert kinds["UPLOAD_QUARANTINED"]["detail"] == {"title": "tool.exe"}
    assert all(item["delivery_status"] == "IN_APP_ONLY" for item in feed["notifications"])
    assert feed["external_delivery"] == "NOT_AVAILABLE" and feed["not_listed"] == 0
    again = remote.client.get("/remote/v1/notifications", headers=remote.owner_headers).json()
    assert [item["notification_id"] for item in again["notifications"]] == [
        item["notification_id"] for item in feed["notifications"]]

    other = remote.client.get("/remote/v1/notifications", headers=remote.viewer_headers).json()["notifications"]
    assert "UPLOAD_QUARANTINED" not in {item["kind"] for item in other}  # another person's file


def test_the_feed_is_newest_first_and_bounded() -> None:
    from pados.remote.notification_feed import MAX_NOTIFICATIONS, notification_feed

    runs = [{"bucket": "FAILED", "project_id": "p", "run_id": f"r{n:03}", "finished_at": f"2026-12-24T00:{n % 60:02}:00Z"}
            for n in range(MAX_NOTIFICATIONS + 7)]
    feed = notification_feed([*runs, {"bucket": "RUNNING", "project_id": "p", "run_id": "x"}], [])
    times = [item["created_at"] for item in feed["notifications"]]
    assert len(times) == MAX_NOTIFICATIONS and times == sorted(times, reverse=True) and feed["not_listed"] == 7
