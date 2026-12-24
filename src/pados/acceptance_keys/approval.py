# SPDX-License-Identifier: AGPL-3.0-only
"""A key that counts already signs for a change of the keys: approve a new one, or rename or revoke an active one.

The WebAuthn checks are the ones of the decisions (``WebAuthnPresenceVerifier``). The signed challenge commits to the
act, the new name and the whole record of the key, belongs to one browser session, is used up by the first attempt and
ends after two minutes. Open challenges are kept in this process, so a restart ends them.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

from pados.acceptance_keys.origins import RP_ID
from pados.acceptance_keys.registry import KeyRecord
from pados.acceptance_keys.service import OWNER, KeyService, checked_label
from pados.identity.errors import KEY_CHALLENGE_INVALID, KEY_CODE_WRONG, KEY_NEEDS_ACTIVE_KEY, IdentityError
from pados.remote.presence import PresenceCredential, PresenceError, WebAuthnPresenceVerifier, user_handle_for
from pados.remote.step_up import CHALLENGE_TTL, StepUpError

_DOMAIN: Final = b"pados.security-key-change.v1\n"  # never the challenge of a decision about a result
_MAX_OPEN_PER_SESSION = 8


class KeyAct(StrEnum):
    APPROVE = "APPROVE"
    RENAME = "RENAME"
    REVOKE = "REVOKE"


@dataclass(frozen=True)
class KeyChange:
    act: KeyAct
    key_id: str
    check_code: str = ""  # only to approve a key that waits
    label: str | None = None  # only to rename


@dataclass(frozen=True)
class _Open:
    holder: str
    digest: bytes
    challenge: bytes
    expires_at: datetime


@dataclass(frozen=True)
class _Shown:
    """What the person sees and signs for."""

    key: KeyRecord
    label: str | None
    signers: tuple[PresenceCredential, ...]
    digest: bytes


class KeyApproval:
    def __init__(self, verifier: WebAuthnPresenceVerifier, last_sign_count: Callable[[str], int]) -> None:
        """``last_sign_count``: the highest counter that a decision recorded for a credential."""
        self._verifier, self._recorded = verifier, last_sign_count
        self._open: dict[str, _Open] = {}
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def _shown(self, keys: KeyService, change: KeyChange) -> _Shown:
        label = checked_label(change.label) if change.act is KeyAct.RENAME else None
        if change.act is KeyAct.APPROVE:
            key = keys.waiting(change.key_id)
            if not key.has_code(change.check_code):
                raise IdentityError(KEY_CODE_WRONG)
        else:
            key = keys.changeable(OWNER, change.key_id)
            if change.act is KeyAct.REVOKE:
                keys.refuse_last(key)
        signers = tuple(item.credential() for item in keys.registry.active(OWNER, RP_ID))
        if not signers:
            raise IdentityError(KEY_NEEDS_ACTIVE_KEY)
        named = json.dumps([change.act.value, label, key.model_dump(mode="json")], sort_keys=True)
        return _Shown(key, label, signers, hashlib.sha256(named.encode("utf-8")).digest())

    def challenge(self, keys: KeyService, holder: str, change: KeyChange) -> dict[str, Any]:
        shown = self._shown(keys, change)
        now, challenge_id = keys.registry.clock(), secrets.token_hex(16)
        challenge = hashlib.sha256(_DOMAIN + secrets.token_bytes(32) + shown.digest).digest()
        with self._lock:
            alive = {name: item for name, item in self._open.items() if item.expires_at > now}
            mine = [name for name, item in alive.items() if item.holder == holder]
            dropped = set(mine[:max(0, len(mine) + 1 - _MAX_OPEN_PER_SESSION)])
            self._open = {**{name: item for name, item in alive.items() if name not in dropped},
                          challenge_id: _Open(holder, shown.digest, challenge, now + CHALLENGE_TTL)}
        return {"challenge_id": challenge_id, "key_id": shown.key.key_id, "expires_at": (now + CHALLENGE_TTL).isoformat(),
                "public_key": self._verifier.request_options(challenge, shown.signers,
                                                             timeout_ms=int(CHALLENGE_TTL.total_seconds() * 1000))}

    def _taken(self, challenge_id: str, holder: str, digest: bytes, now: datetime) -> bytes:
        with self._lock:
            found = self._open.get(challenge_id)
            if found is None or found.holder != holder:  # another session cannot use it up either
                raise IdentityError(KEY_CHALLENGE_INVALID)
            self._open = {name: item for name, item in self._open.items() if name != challenge_id}
        if found.expires_at <= now or not secrets.compare_digest(found.digest, digest):
            raise IdentityError(KEY_CHALLENGE_INVALID)
        return found.challenge

    def perform(self, keys: KeyService, holder: str, change: KeyChange, challenge_id: str,
                assertion: Mapping[str, Any]) -> dict[str, Any]:
        shown = self._shown(keys, change)
        challenge = self._taken(challenge_id, holder, shown.digest, keys.registry.clock())
        try:
            signed = self._verifier.verify_assertion(assertion, challenge=challenge, credentials=shown.signers,
                                                     user_handle=user_handle_for(OWNER))
        except PresenceError as exc:
            raise StepUpError(f"APPROVAL_PRESENCE_{exc.code}") from exc
        self._check_count(signed.credential_id, signed.sign_count)
        if change.act is KeyAct.APPROVE:
            return keys.approved(shown.key, signed.credential_id)
        if change.act is KeyAct.REVOKE:
            return keys.revoke_signed(shown.key, signed.credential_id)
        return keys.rename_signed(shown.key, shown.label or "", signed.credential_id)

    def _check_count(self, credential_id: str, count: int) -> None:
        """Once a key has reported a counter, it must increase, over changes and decisions together."""
        recorded = self._recorded(credential_id)
        with self._lock:
            last = max(recorded, self._counts.get(credential_id, 0))
            if last > 0 and count <= last:
                raise StepUpError("APPROVAL_PRESENCE_SIGN_COUNT_REGRESSION")
            self._counts = {**self._counts, credential_id: count}
