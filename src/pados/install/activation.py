# SPDX-License-Identifier: AGPL-3.0-only
"""``pados restore --activate``: use what was just restored, and say what a person still has to do on this computer.

Only the lines that a restore returns (database names and folders) change in ``config/pados.env``. The file as it was
stays beside it, so going back is one rename. Nothing that is a permission moves with a backup: pairings, sign-ins,
credentials, model authorizations and devices are made again here, by a person.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pados.enterprise.secrets import looks_like_secret
from pados.install.backup_errors import BackupError
from pados.install.envfile import PASSWORD_REF_KEY, ConfigFileError, parse_env_text


def _text(config: Path) -> str:
    try:
        text = config.read_text(encoding="utf-8-sig")
        parse_env_text(text)
    except (OSError, ConfigFileError, UnicodeError):
        raise BackupError("ACTIVATE_CONFIG_NOT_USABLE") from None
    return text


def kept_copy(config: Path, suffix: str) -> Path:
    return config.with_name(f"{config.name}.before-{suffix}")


def check(config: Path, suffix: str) -> None:
    """Before anything is restored: the file can be read, and an earlier copy would not be replaced."""
    _text(config)
    if kept_copy(config, suffix).exists():
        raise BackupError("ACTIVATE_COPY_EXISTS")


def changed_text(text: str, settings: Mapping[str, str]) -> str:
    """``text`` with exactly these keys set: a line that names one is replaced where it is, the others are added."""
    for key, value in settings.items():
        if any(character in value for character in "\r\n\x00") or value != value.strip() or looks_like_secret(value):
            raise BackupError("ACTIVATE_VALUE_REFUSED")
        if parse_env_text(f"{key}={value}") != {key: value}:
            raise BackupError("ACTIVATE_VALUE_REFUSED")
    left, lines = dict(settings), []
    for line in text.splitlines():
        key = line.partition("=")[0].strip()
        lines.append(f"{key}={left.pop(key)}" if not line.lstrip().startswith("#") and key in left else line)
    return "\n".join([*lines, *(f"{key}={value}" for key, value in left.items())]) + "\n"


def _write_new(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(text.encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())


def activate(config: Path, suffix: str, settings: Mapping[str, str]) -> dict[str, Any]:
    before = _text(config)
    after, copy, fresh = changed_text(before, settings), kept_copy(config, suffix), config.with_name(f"{config.name}.new")
    try:
        fresh.unlink(missing_ok=True)
        _write_new(copy, before)
        _write_new(fresh, after)
        os.replace(fresh, config)
    except OSError:
        raise BackupError("ACTIVATE_NOT_WRITTEN") from None
    return {"status": "ACTIVATED", "config": str(config), "previous_config": str(copy), "changed": sorted(settings),
            "checklist": checklist(parse_env_text(after))}


def checklist(values: Mapping[str, str]) -> list[dict[str, str]]:
    """What a backup does not hold, in the order in which it is needed."""
    steps = [("DATABASE_PASSWORD", f"The database password is not in a backup. Here it comes from "
                                   f"{values.get(PASSWORD_REF_KEY) or 'the environment'}: set it on this computer.", "pados doctor"),
             ("START", "Start PADOS with the restored data and look at a few projects.", "pados up"),
             ("PAIRING", "Pair each browser and sign in again. Pairings of the old computer do not work here.", "pados device pair"),
             ("MODELS", "Connect, measure, register and authorize the models of this computer.", "pados model list"),
             ("DEVICES", "Add and authorize other computers again. On each of them, print a new join code first.", "pados node add"),
             ("API_KEYS", "Set the environment variables that hold API keys. Their values are not in a backup.", ""),
             ("OLD_COMPUTER", "Stop PADOS on the old computer, so that work goes on in one place only.", "pados down")]
    return [{"step": step, "text": text, "command": command} for step, text, command in steps]
