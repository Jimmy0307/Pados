# SPDX-License-Identifier: AGPL-3.0-only
"""The key registry: one owner-only file of public keys in the identity store directory.

Every load checks the file's owner-only protection and a keyed digest over its content (``server.key``), so a file that
was edited, replaced or damaged gives no keys at all (``KEY_REGISTRY_TAMPERED``) instead of the keys somebody wrote into
it. The digest cannot stop a program that already runs as the owner and reads ``server.key``
(docs/identity/THREAT_MODEL.md says so). The server and the terminal commands change the file under one lock that holds
across processes.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from pados.identity import fs_security
from pados.identity.errors import (
    IDENTITY_STORE_INSECURE,
    KEY_REGISTRY_TAMPERED,
    KEY_REGISTRY_UNAVAILABLE,
    IdentityError,
)
from pados.identity.store import IdentityStore, replace_private_bytes
from pados.lifecycle.fswalk import FsPolicyError
from pados.lifecycle.locking import exclusive_lock
from pados.logging_config import get_logger
from pados.remote.presence import PresenceCredential, parse_presence_credential

REGISTRY_FILE = "acceptance-keys.json"
_MADE_FILE = ".acceptance-keys.made"  # there were keys here: a missing key file is then no empty list
_LOCK_FILE = ".acceptance-keys.lock"
_SCHEMA: Final = "pados.identity.acceptance-keys.v1"
_MAX_BYTES = 1024 * 1024
PENDING_TTL = timedelta(minutes=10)


class KeyStatus(StrEnum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"


class KeyRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    key_id: Annotated[str, StringConstraints(pattern=r"^key_[0-9a-f]{16}$")]
    actor_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")]
    rp_id: Annotated[str, StringConstraints(min_length=1, max_length=253)]
    credential_id: Annotated[str, StringConstraints(min_length=1, max_length=1400)]
    algorithm: int
    public_key_cose: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    label: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    status: KeyStatus = KeyStatus.PENDING
    # A passkey that its provider copies to other devices of the person (WebAuthn's backup-eligible flag).
    synced: bool = False
    registered_from: Annotated[str, StringConstraints(max_length=64)] = ""  # the paired device or REMOTE
    registered_at: datetime
    confirmed_at: datetime | None = None
    confirmed_by: Annotated[str, StringConstraints(max_length=128)] | None = None
    revoked_at: datetime | None = None

    def credential(self) -> PresenceCredential:
        return parse_presence_credential({"credential_id": self.credential_id, "algorithm": self.algorithm,
                                          "public_key_cose": self.public_key_cose, "label": self.label})

    @property
    def check_code(self) -> str:
        """What the page shows and the person types: it names exactly this public key for exactly this owner."""
        named = "\n".join((_SCHEMA, self.key_id, self.actor_id, self.rp_id, self.credential_id, self.public_key_cose))
        code = base64.b32encode(hashlib.sha256(named.encode()).digest()).decode("ascii")[:8]
        return f"{code[:4]}-{code[4:]}"

    def has_code(self, typed: str) -> bool:
        plain = "".join(char for char in typed.upper() if char.isalnum())
        return hmac.compare_digest(plain.encode("utf-8"), self.check_code.replace("-", "").encode("ascii"))

    def expired(self, now: datetime) -> bool:
        return self.status is KeyStatus.PENDING and self.registered_at + PENDING_TTL <= now


class _Document(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Annotated[str, StringConstraints(pattern=r"^pados\.identity\.acceptance-keys\.v1$")] = _SCHEMA
    keys: tuple[KeyRecord, ...] = Field(default=(), max_length=1000)
    seal: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


def _refused(code: str, reason: str) -> IdentityError:
    get_logger("pados.identity").error("identity.keys.refused", error_code=code, reason=reason)
    return IdentityError(code)


def utc_now() -> datetime:
    return datetime.now(UTC)


class KeyRegistry:
    def __init__(self, store: IdentityStore, *, clock: Callable[[], datetime] = utc_now) -> None:
        self.store, self.clock = store, clock
        self.path = store.directory / REGISTRY_FILE
        self._made = store.directory / _MADE_FILE

    @classmethod
    def at(cls, directory: str | Path, *, clock: Callable[[], datetime] = utc_now) -> KeyRegistry:
        return cls(IdentityStore(Path(directory).expanduser().resolve()), clock=clock)

    def _seal(self, keys: tuple[KeyRecord, ...]) -> str:
        sealing_key = hmac.new(self.store.server_key(), _SCHEMA.encode(), hashlib.sha256).digest()
        body = json.dumps([item.model_dump(mode="json") for item in keys], sort_keys=True, separators=(",", ":"))
        return hmac.new(sealing_key, body.encode(), hashlib.sha256).hexdigest()

    def load(self) -> tuple[KeyRecord, ...]:
        """All records that still count: a pending one is gone after ``PENDING_TTL``."""
        now = self.clock()
        return tuple(item for item in self._read() if not item.expired(now))

    def _read(self) -> tuple[KeyRecord, ...]:
        if not os.path.lexists(self.path):
            return self._missing()
        self._check_protection()
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return self._missing()
        except OSError as exc:
            raise _refused(KEY_REGISTRY_UNAVAILABLE, "unreadable") from exc
        try:
            if len(raw) > _MAX_BYTES:
                raise ValueError("too large")
            document = _Document.model_validate(json.loads(raw.decode("utf-8")))
            for item in document.keys:
                item.credential()
        except (UnicodeDecodeError, ValueError, ValidationError) as exc:
            raise _refused(KEY_REGISTRY_TAMPERED, "invalid_document") from exc
        if not hmac.compare_digest(document.seal, self._seal(document.keys)):
            raise _refused(KEY_REGISTRY_TAMPERED, "seal_mismatch")
        return document.keys

    def _missing(self) -> tuple[KeyRecord, ...]:
        """No key was ever stored, or somebody deleted the file and with it the revocations: then nothing counts."""
        if os.path.lexists(self._made):
            raise _refused(KEY_REGISTRY_TAMPERED, "missing_document")
        return ()

    def _check_protection(self) -> None:
        try:
            reason = "symlink" if self.path.is_symlink() else fs_security.problem(self.path)
        except fs_security.StoreInsecure as exc:
            reason = exc.reason
        except OSError:
            reason = "acl_unreadable"
        if reason is not None:
            raise _refused(IDENTITY_STORE_INSECURE, reason)

    def save(self, keys: tuple[KeyRecord, ...]) -> None:
        """Only inside ``changing``."""
        document: dict[str, Any] = {"schema_version": _SCHEMA, "seal": self._seal(keys),
                                    "keys": [item.model_dump(mode="json") for item in keys]}
        try:
            replace_private_bytes(self.path, json.dumps(document, sort_keys=True, indent=1).encode("utf-8"))
            if not os.path.lexists(self._made):
                replace_private_bytes(self._made, b"")
        except OSError as exc:
            raise _refused(KEY_REGISTRY_UNAVAILABLE, "unwritable") from exc

    @contextmanager
    def replacing(self) -> Iterator[None]:
        """Every other server and terminal command is kept out until the block ends."""
        self.store.server_key()  # creates the protected directory on first use
        try:
            with exclusive_lock(self.store.directory / _LOCK_FILE):
                yield
        except (FsPolicyError, OSError) as exc:
            raise _refused(KEY_REGISTRY_UNAVAILABLE, "lock") from exc

    @contextmanager
    def changing(self) -> Iterator[tuple[KeyRecord, ...]]:
        """``replacing`` with the current records."""
        with self.replacing():
            yield self.load()

    # --- what the verifiers read ----------------------------------------------------------------------------------
    def active(self, actor_id: str, rp_id: str) -> tuple[KeyRecord, ...]:
        return tuple(item for item in self.load() if item.status is KeyStatus.ACTIVE and item.actor_id == actor_id
                     and item.rp_id == rp_id)

    def revoked_credentials(self) -> frozenset[str]:
        return frozenset(item.credential_id for item in self.load() if item.status is KeyStatus.REVOKED)
