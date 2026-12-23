# SPDX-License-Identifier: AGPL-3.0-only
"""Change settings in ``config/pados.env`` without a text editor: the file is replaced whole or not at all.

Comments, order and every other line stay. A value that looks like a credential is refused, as in ``pados init``.
"""
from __future__ import annotations

import os
import secrets
import shutil
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from pados.enterprise.secrets import looks_like_secret
from pados.install.envfile import ConfigFileError, parse_env_text, read_config
from pados.install.home import config_file
from pados.lifecycle.atomic_replace import replace_with_retry

_ENCODING = "utf-8-sig"


def _key_of(line: str) -> str | None:
    text = line.strip()
    return None if not text or text.startswith("#") or "=" not in text else text.partition("=")[0].strip()


def changed_text(text: str, changes: Mapping[str, str | None]) -> str:
    """``None`` takes a setting out. A setting that is not in the file is added at the end."""
    for key, value in changes.items():
        if value is not None and (not value.isprintable() or value != value.strip() or looks_like_secret(value)
                                  or (value[:1] in {"'", '"'} and value[:1] == value[-1:])):
            raise ConfigFileError("CONFIG_VALUE_REFUSED")
        if key == "PADOS_DB_PASSWORD" and value:
            raise ConfigFileError("CONFIG_VALUE_REFUSED")
    left = dict(changes)
    lines = []
    for line in text.splitlines():
        name = _key_of(line)
        if name is None or name not in changes:
            lines.append(line)
        elif (new := left.pop(name)) is not None:
            lines.append(f"{name}={new}")
    lines += [f"{key}={value}" for key, value in left.items() if value is not None]
    result = "\n".join(lines) + "\n"
    parse_env_text(result)
    return result


def write_text(path: Path, text: str) -> None:
    """Owner-only on POSIX; on Windows a file made in ``config`` inherits the protected list of that directory."""
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        replace_with_retry(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def update_config(home: Path, changes: Mapping[str, str | None], *, keep_copy: bool = False) -> dict[str, str | None]:
    """Apply the changes and return what the same settings were before. ``keep_copy`` leaves the old file beside it."""
    path = config_file(home)
    before = read_config(path)
    text = changed_text(path.read_text(encoding=_ENCODING), changes)
    if keep_copy:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        shutil.copy2(path, path.with_name(f"{path.name}.before-{stamp}"))
    write_text(path, text)
    return {key: before.get(key) for key in changes}
