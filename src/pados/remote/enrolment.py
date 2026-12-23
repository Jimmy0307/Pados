# SPDX-License-Identifier: AGPL-3.0-only
"""An approval device between the browser that made it and the person at the terminal who accepts it.

The server only *remembers* a device that a signed-in actor described; it never changes the configuration, so no browser
session can give itself the power to approve. The owner accepts it with ``pados remote confirm`` on this computer, by
typing the check code that the browser shows. The code is made from the device's public key: another device, sent by
somebody else at the same moment, has another code.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pados.connectivity.storage import store_lock
from pados.lifecycle.atomic_replace import replace_with_retry
from pados.remote.presence import parse_presence_credential

SCHEMA = "pados.remote.pending-enrolments.v1"
TTL = timedelta(minutes=10)
MAX_PENDING = 8
_FIELDS = ("credential_id", "algorithm", "public_key_cose", "label")
_CODE = re.compile(r"^[A-Z2-7]{12}$")


class EnrolmentError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _now() -> datetime:
    return datetime.now(UTC)


def check_code(actor_id: str, descriptor: Mapping[str, Any]) -> str:
    """60 bits over the actor and the public key, as ``XXXX-XXXX-XXXX``."""
    bound = json.dumps([actor_id, descriptor["credential_id"], descriptor["algorithm"], descriptor["public_key_cose"]])
    text = base64.b32encode(hashlib.sha256(bound.encode()).digest()).decode("ascii")[:12]
    return "-".join((text[:4], text[4:8], text[8:]))


class PendingEnrolments:
    """A small owner-only file beside the intent ledger. Public keys only."""

    def __init__(self, path: Path, clock: Callable[[], datetime] = _now) -> None:
        self._path, self._clock = path, clock

    def _read(self) -> list[dict[str, Any]]:
        try:
            document = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            raise EnrolmentError("PENDING_ENROLMENTS_UNREADABLE") from None
        rows = document.get("pending") if isinstance(document, dict) and document.get("schema") == SCHEMA else None
        if not isinstance(rows, list):
            raise EnrolmentError("PENDING_ENROLMENTS_UNREADABLE")
        now = self._clock()
        return [row for row in rows if datetime.fromisoformat(row["expires_at"]) > now]

    def _write(self, rows: list[dict[str, Any]]) -> None:
        temporary = self._path.with_name(self._path.name + ".tmp")
        temporary.unlink(missing_ok=True)
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump({"schema": SCHEMA, "pending": rows}, handle, indent=1)
        temporary.chmod(0o600)
        replace_with_retry(temporary, self._path)

    def add(self, actor_id: str, descriptor: Mapping[str, Any]) -> dict[str, str]:
        """Remember a verified descriptor. An actor has one open request: a new one takes the place of the old."""
        row = {key: descriptor[key] for key in _FIELDS}
        parse_presence_credential(row)
        with store_lock(self._path):
            rows = [item for item in self._read() if item["actor_id"] != actor_id]
            if len(rows) >= MAX_PENDING:
                raise EnrolmentError("TOO_MANY_PENDING_ENROLMENTS")
            expires = (self._clock() + TTL).isoformat()
            self._write([*rows, {"actor_id": actor_id, "descriptor": row, "expires_at": expires}])
        return {"check_code": check_code(actor_id, row), "expires_at": expires}

    def waiting(self) -> list[dict[str, Any]]:
        with store_lock(self._path):
            return self._read()

    def take(self, typed: str) -> dict[str, Any]:
        """The one request with this check code, taken out of the list."""
        code = typed.strip().upper().replace("-", "").replace(" ", "")
        if not _CODE.fullmatch(code):
            raise EnrolmentError("CHECK_CODE_INVALID")
        with store_lock(self._path):
            rows = self._read()
            # Computed again from what is in the file, never read from it.
            match = [row for row in rows if check_code(row["actor_id"], row["descriptor"]).replace("-", "") == code]
            if len(match) != 1:
                raise EnrolmentError("CHECK_CODE_NOT_FOUND")
            self._write([row for row in rows if row is not match[0]])
        return match[0]
