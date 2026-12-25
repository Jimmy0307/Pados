# SPDX-License-Identifier: AGPL-3.0-only
"""PADOS took another port because another program had its own: a bookmark can now lead to that program, or to another PADOS.

The start page says so once, after the browser really showed it. ``pados status`` says so for as long as the new port is the
one in use (packages/cli/lib/address-notice.js reads the same file)."""
from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.install.config_edit import write_text

RECORD = "address-changed.json"
SCHEMA = "pados.install.address-changed.v1"


def _path(home: Path) -> Path:
    return home / "state" / RECORD


def read(home: Path) -> dict[str, Any] | None:
    try:
        record = json.loads(_path(home).read_text(encoding="utf-8"))
        if record["schema"] != SCHEMA:
            return None
        return {"from": int(record["from"]), "to": int(record["to"]), "at": str(record["at"]), "shown": bool(record["shown"])}
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return None


def _write(home: Path, record: dict[str, Any]) -> None:
    write_text(_path(home), json.dumps({"schema": SCHEMA, **record}, sort_keys=True) + "\n")


def remember(home: Path, old: int, new: int) -> None:
    """Several changes that nobody has read yet are one: from the port that the person knows to the last one."""
    earlier = read(home)
    known = earlier["from"] if earlier and not earlier["shown"] and earlier["to"] == old else old
    if known == new:
        _path(home).unlink(missing_ok=True)
        return
    _write(home, {"from": known, "to": new, "at": datetime.now(UTC).isoformat(), "shown": False})


def unread(home: Path, port: int | None) -> dict[str, int] | None:
    record = read(home)
    return {"from": record["from"], "to": record["to"]} if record and not record["shown"] and record["to"] == port else None


def was_shown(home: Path) -> None:
    record = read(home)
    if record:
        with contextlib.suppress(OSError):  # then it is said once more
            _write(home, {**record, "shown": True})
