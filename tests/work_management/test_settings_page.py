# SPDX-License-Identifier: AGPL-3.0-only
"""The settings page: sources, no secrets, and a guarded, audited, validated change."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pados.config import Settings
from pados.owner_settings import EDITABLE, OwnerSettingsError, read_document
from pados.work_management import settings_page
from pados.work_management.common import WorkRefused
from pados.work_management.settings_page import SettingChange, change_setting, settings_view

TTL = "PADOS_APPROVAL_TTL_SECONDS"


class Recorder:
    """Stands in for the database session: keeps the audit events."""

    def __init__(self, fail: bool = False) -> None:
        self.events: list[Any] = []
        self.fail = fail

    def execute(self, _sql: Any, values: Any) -> None:
        self.events.append(values)

    def flush(self) -> None:
        if self.fail:
            raise RuntimeError("database gone")


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    for name in (*EDITABLE, "PADOS_DB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "settings.json"
    monkeypatch.setenv("PADOS_SETTINGS_FILE", str(path))
    return path


def change(key: str, value: str | None, revision: int = 0, session: Any = None) -> int:
    return change_setting(session or Recorder(), key, SettingChange(value=value, expected_revision=revision))


def entry(view: dict[str, Any], key: str) -> dict[str, Any]:
    return next(item for part in view["sections"] for item in part["settings"] if item["key"] == key)


def test_a_reset_is_checked_with_the_value_it_falls_back_to(store: Path) -> None:
    """Without its session time, the saved idle time would be above the default and PADOS would not start again."""
    session_ttl, idle = "PADOS_IDENTITY_SESSION_TTL_SECONDS", "PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS"
    change(session_ttl, "2592000")
    change(idle, "2592000", 1)
    with pytest.raises(WorkRefused, match="SETTINGS_DO_NOT_FIT_TOGETHER"):
        change(session_ttl, None, 2)
    assert read_document(store)["values"][session_ttl] == "2592000"
    change(idle, None, 2)
    assert change(session_ttl, None, 3) == 4
    assert [item.name for item in store.parent.iterdir() if item.name.endswith(".check")] == []


def test_a_change_is_stored_with_history_and_needs_a_restart(store: Path) -> None:
    running, session = Settings(), Recorder()
    assert change(TTL, " 3600 ", session=session) == 1
    view = settings_view(running)
    shown = entry(view, TTL)
    assert (shown["value"], shown["after_restart"], shown["source"]) == (86400, 3600, "OWNER_SETTINGS")
    assert view["restart_required"] is True and view["revision"] == 1
    assert view["history"][0] | {"at": ""} == {"at": "", "revision": 1, "key": TTL, "before": None, "after": "3600"}
    assert session.events[0]["event_type"] == "SETTINGS_CHANGED"
    assert Settings().approval_ttl_seconds == 3600  # what a new process reads
    assert change(TTL, None, 1) == 2 and Settings().approval_ttl_seconds == 86400
    assert settings_view(running)["restart_required"] is False


def test_an_old_page_can_not_overwrite_and_the_same_value_is_no_change(store: Path) -> None:
    change(TTL, "3600")
    with pytest.raises(WorkRefused, match="SETTINGS_CHANGED_SINCE_READ"):
        change(TTL, "7200", 0)
    assert change(TTL, "3600", 1) == 1


@pytest.mark.parametrize(("key", "value", "code"), [
    (TTL, "10", "SETTING_VALUE_INVALID"), (TTL, "1e3", "SETTING_VALUE_INVALID"), (TTL, "", "SETTING_VALUE_INVALID"),
    ("PADOS_STEP_DRIVER_ENABLED", "maybe", "SETTING_VALUE_INVALID"),
    ("PADOS_LOG_LEVEL", "LOUD", "SETTING_VALUE_INVALID"), ("PADOS_DB_HOST", "example.org", "SETTING_NOT_EDITABLE"),
    ("PADOS_CONTROL_API_TOKEN_HASH", "x", "SETTING_NOT_EDITABLE"),
    ("PADOS_IDENTITY_SESSION_TTL_SECONDS", "600", "SETTINGS_DO_NOT_FIT_TOGETHER"),  # below the idle time
])
def test_what_is_refused_changes_nothing(store: Path, key: str, value: str, code: str) -> None:
    with pytest.raises(WorkRefused, match=code):
        change(key, value)
    assert not store.exists()


def test_background_runs_can_be_switched_off(store: Path) -> None:
    assert Settings().step_driver_enabled is True
    change("PADOS_STEP_DRIVER_ENABLED", "FALSE")
    assert Settings().step_driver_enabled is False
    shown = entry(settings_view(Settings()), "PADOS_STEP_DRIVER_ENABLED")
    assert (shown["value"], shown["choices"], shown["editable"]) == (False, ["true", "false"], True)


def test_a_setting_of_the_environment_is_shown_and_not_editable(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TTL, "900")
    shown = entry(settings_view(Settings()), TTL)
    assert (shown["value"], shown["source"], shown["editable"]) == (900, "ENVIRONMENT", False)
    with pytest.raises(WorkRefused, match="SETTING_SET_BY_ENVIRONMENT"):
        change(TTL, "3600")


def test_the_owner_file_wins_over_dotenv(store: Path) -> None:
    Path(".env").write_text(f"{TTL}=900\n", encoding="utf-8")
    assert entry(settings_view(Settings()), TTL)["source"] == "DOTENV"
    change(TTL, "3600")
    assert Settings().approval_ttl_seconds == 3600


def test_no_secret_and_no_full_path_is_returned(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_DB_PASSWORD", "hunter2-secret")
    monkeypatch.setenv("PADOS_PRODUCT_WORKSPACE_ROOT", "/srv/someone/pados/work")
    view = settings_view(Settings())
    text = json.dumps(view, default=str)
    assert "hunter2" not in text and "someone" not in text
    assert entry(view, "PADOS_DB_PASSWORD")["value"] == "SET"
    assert entry(view, "PADOS_CONTROL_API_TOKEN_HASH")["value"] == "DEFAULT_IN_USE"
    assert Settings().control_api_token_hash not in text


def test_without_the_audit_event_nothing_is_written(store: Path) -> None:
    with pytest.raises(RuntimeError):
        change(TTL, "3600", session=Recorder(fail=True))
    assert not store.exists()


@pytest.mark.parametrize("content", ["{", "[]", '{"schema": "other"}', json.dumps({
    "schema": "pados.owner-settings.v1", "revision": 1, "history": [], "values": {"PADOS_DB_HOST": "example.org"}})])
def test_a_damaged_or_extended_file_stops_the_start(store: Path, content: str) -> None:
    store.write_text(content, encoding="utf-8")
    with pytest.raises(OwnerSettingsError, match="SETTINGS_FILE_INVALID"):
        Settings()
    with pytest.raises(WorkRefused, match="SETTINGS_FILE_INVALID"):
        settings_view(object())


def test_the_history_is_bounded(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings_page, "HISTORY_MAX", 3)
    for revision in range(5):
        change(TTL, str(600 + revision), revision)
    assert [item["revision"] for item in read_document(store)["history"]] == [3, 4, 5]
