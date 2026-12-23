# SPDX-License-Identifier: AGPL-3.0-only
"""The settings page: effective settings with their source, and the few that may be changed from the browser.

Reading never returns a protected value, only whether it is SET, NOT_SET or DEFAULT_IN_USE. Paths are
shortened to their last part, because the ones before it name the person's account.

Writing goes to the owner settings file (``pados.owner_settings``): one key from a closed list, checked together with
all other settings by the same ``Settings`` model that reads them at start, guarded by the file's revision, kept with
its history inside the file and recorded as ``SETTINGS_CHANGED`` in the audit events. A key that the environment sets
is refused here, because the change would have no effect. A running process keeps the settings it started with, so a
change always says that a restart is needed.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from pados.config import Settings
from pados.connectivity.storage import atomic_write_json, store_lock
from pados.control import service as control_service
from pados.owner_settings import EDITABLE, OwnerSettingsError, read_document
from pados.work_management.common import WorkRefused

HISTORY_MAX = 100
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
_CHOICES = {"PADOS_LOG_LEVEL": LOG_LEVELS, "PADOS_STEP_DRIVER_ENABLED": ("true", "false")}
_NUMBERS = {"PADOS_APPROVAL_TTL_SECONDS": (300, 604800), "PADOS_LOCAL_INFERENCE_TIMEOUT_SECONDS": (1, 600),
            "PADOS_IDENTITY_SESSION_TTL_SECONDS": (300, 2592000), "PADOS_IDENTITY_IDLE_TIMEOUT_SECONDS": (120, 2592000)}
_PROTECTED = ("db_password", "control_api_token_hash")
_PATHS = frozenset({"product_workspace_root", "product_object_root", "artifact_root", "settings_file", "obsidian_vault"})
_CONFIGURED = frozenset({"model_catalog_path", "storage_policy_path", "remote_config", "enterprise_config",
                         "compute_nodes_config", "connectivity_config", "machines_config", "identity_oidc_config"})
SECTIONS: dict[str, tuple[str, ...]] = {
    "general": ("env", "runtime_mode", "log_level", "settings_file"),
    "work": ("step_driver_enabled", "step_driver_workers", "schedules_enabled", "approval_ttl_seconds", "local_inference_timeout_seconds", "product_loop_enabled",
             "product_loop_cloud_max_classification"),
    "sessions": ("identity_sessions_enabled", "identity_session_ttl_seconds", "identity_idle_timeout_seconds",
                 "identity_cookie_secure"),
    "storage": ("db_host", "db_port", "operational_database_name", "operational_revision", "product_workspace_root",
                "product_object_root", "artifact_root", "storage_policy_path", "obsidian_vault",
                "obsidian_max_classification"),
    "optional": ("model_catalog_path", "remote_config", "enterprise_config", "compute_nodes_config",
                 "connectivity_config", "machines_config", "identity_oidc_config"),
    "protected": _PROTECTED,
}


class SettingChange(BaseModel):
    """``value`` null goes back to the value without the owner file."""

    value: str | None = Field(default=None, max_length=40)
    expected_revision: int = Field(ge=0)


def _alias(name: str) -> str:
    return str(Settings.model_fields[name].alias)


def _dotenv_keys() -> set[str]:
    """Names set in ``.env``, or in the configuration file of an installation (never the values)."""
    try:
        lines = Path(os.environ.get("PADOS_CONFIG_FILE", "").strip() or ".env").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return set()
    return {line.split("=", 1)[0].removeprefix("export ").strip() for line in lines
            if "=" in line and not line.lstrip().startswith("#")}


def _source(alias: str, stored: Mapping[str, str], dotenv: set[str], environ: Mapping[str, str]) -> str:
    if alias in environ:
        return "ENVIRONMENT"
    if alias in stored:
        return "OWNER_SETTINGS"
    return "DOTENV" if alias in dotenv else "DEFAULT"


def _shown(settings: Any, name: str) -> Any:
    value = getattr(settings, name)
    if name in _PROTECTED:
        default = Settings.model_fields[name].default
        return "NOT_SET" if not value else "DEFAULT_IN_USE" if value == default else "SET"
    if name in _CONFIGURED:
        return "SET" if value else "NOT_SET"
    if name in _PATHS:
        return f"…/{PurePath(str(value)).name}" if value else "NOT_SET"
    return value


def _next_settings() -> Settings:
    try:
        return Settings()
    except (ValidationError, OwnerSettingsError) as exc:
        raise WorkRefused("SETTINGS_FILE_INVALID") from exc


def _settings_of(section: dict[str, Any]) -> list[dict[str, Any]]:
    return list(section["settings"])


def settings_view(running: Any, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    active = os.environ if environ is None else environ
    after = _next_settings()
    document = read_document(Path(after.settings_file).expanduser())
    dotenv = _dotenv_keys()

    def item(name: str) -> dict[str, Any]:
        alias = _alias(name)
        source = _source(alias, document["values"], dotenv, active)
        shown, upcoming = _shown(running, name), _shown(after, name)
        low, high = _NUMBERS.get(alias, (None, None))
        return {"key": alias, "value": shown, "source": source, "editable": alias in EDITABLE and source != "ENVIRONMENT",
                "after_restart": upcoming if upcoming != shown else None, "minimum": low, "maximum": high,
                "choices": list(_CHOICES[alias]) if alias in _CHOICES else None}

    sections: list[dict[str, Any]] = [{"id": section, "settings": [item(name) for name in names]} for section, names in SECTIONS.items()]
    return {"revision": document["revision"], "sections": sections, "history": list(reversed(document["history"]))[:20],
            "restart_required": any(entry["after_restart"] is not None for part in sections for entry in _settings_of(part))}


def _checked(key: str, value: str) -> str:
    cleaned = value.strip()
    if key in _CHOICES:
        chosen = next((one for one in _CHOICES[key] if one.upper() == cleaned.upper()), None)
        if chosen is None:
            raise WorkRefused("SETTING_VALUE_INVALID", 422, ", ".join(_CHOICES[key]))
        return chosen
    low, high = _NUMBERS[key]
    if not cleaned.isascii() or not cleaned.isdigit() or not low <= int(cleaned) <= high:
        raise WorkRefused("SETTING_VALUE_INVALID", 422, f"{low}-{high}")
    return str(int(cleaned))


def _consistent(path: Path, document: Mapping[str, Any]) -> None:
    """The next start must accept this file (for example: idle time not above the session time).

    The proposed file is read by ``Settings`` itself, from a name beside the real one, so that a removed key is
    checked with the value it falls back to.
    """
    trial = path.with_name(f"{path.name}.check")
    atomic_write_json(trial, dict(document))
    try:
        Settings(PADOS_SETTINGS_FILE=str(trial))
    except ValidationError as exc:
        raise WorkRefused("SETTINGS_DO_NOT_FIT_TOGETHER", 422) from exc
    finally:
        trial.unlink(missing_ok=True)


def change_setting(session: Session, key: str, change: SettingChange,
                   environ: Mapping[str, str] | None = None) -> int:
    """Save one setting. Returns the new revision.

    The caller commits the audit event right after. If the connection is lost at that moment the file is ahead of the
    audit events; its own history still holds the change.
    """
    if key not in EDITABLE:
        raise WorkRefused("SETTING_NOT_EDITABLE", 403)
    if key in (os.environ if environ is None else environ):
        raise WorkRefused("SETTING_SET_BY_ENVIRONMENT")
    path = Path(_next_settings().settings_file).expanduser()
    with store_lock(path):
        document = read_document(path)
        if document["revision"] != change.expected_revision:
            raise WorkRefused("SETTINGS_CHANGED_SINCE_READ")
        before = document["values"].get(key)
        after = None if change.value is None else _checked(key, change.value)
        if before == after:
            return int(document["revision"])
        kept = {name: value for name, value in document["values"].items() if name != key}
        values = kept if after is None else {**kept, key: after}
        revision = int(document["revision"]) + 1
        entry = {"at": datetime.now(UTC).isoformat(), "revision": revision, "key": key, "before": before,
                 "after": after}
        proposed = {**document, "revision": revision, "values": values,
                    "history": [*document["history"], entry][-HISTORY_MAX:]}
        _consistent(path, proposed)
        control_service.append_sync_event(session, None, "SETTINGS_CHANGED", entry)
        session.flush()  # a database that refuses the audit event stops the change before the file is written
        atomic_write_json(path, proposed)
    return revision
