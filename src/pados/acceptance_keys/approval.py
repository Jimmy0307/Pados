# SPDX-License-Identifier: AGPL-3.0-only
"""A key that counts already lets another one count: one user-verified assertion over exactly the new key.

The WebAuthn checks are the ones of the decisions (``WebAuthnPresenceVerifier``). The signed challenge commits to the
whole record of the new key, belongs to one browser session, is used up by the first attempt and ends after two
minutes. Open challenges are kept in this process, so a restart ends them.
"""
from __future__ import annotations

import hashlib
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from pados.acceptance_keys.origins import RP_ID
from pados.acceptance_keys.registry import KeyRecord
from pados.acceptance_keys.service import OWNER, KeyService
from pados.identity.errors import KEY_CHALLENGE_INVALID, KEY_CODE_WRONG, KEY_NEEDS_ACTIVE_KEY, IdentityError
from pados.remote.presence import PresenceCredential, PresenceError, WebAuthnPresenceVerifier, user_handle_for
from pados.remote.step_up import CHALLENGE_TTL, StepUpError

_DOMAIN: Final = b"pados.security-key-approval.v1\n"  # never the challenge of a decision about a result
_MAX_OPEN_PER_SESSION = 8


@dataclass(frozen=True)
class _Open:
    holder: str
    key_digest: bytes
    challenge: bytes
    expires_at: datetime


def _digest(key: KeyRecord) -> bytes:
    return hashlib.sha256(key.model_dump_json().encode("utf-8")).digest()


class KeyApproval:
    def __init__(self, verifier: WebAuthnPresenceVerifier, last_sign_count: Callable[[str], int]) -> None:
        """``last_sign_count``: the highest counter that a decision recorded for a credential."""
        self._verifier, self._recorded = verifier, last_sign_count
        self._open: dict[str, _Open] = {}
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def _shown(self, keys: KeyService, key_id: str, check_code: str) -> tuple[KeyRecord, list[PresenceCredential]]:
        key = keys.waiting(key_id)
        if not key.has_code(check_code):
            raise IdentityError(KEY_CODE_WRONG)
        signers = [item.credential() for item in keys.registry.active(OWNER, RP_ID)]
        if not signers:
            raise IdentityError(KEY_NEEDS_ACTIVE_KEY)
        return key, signers

    def challenge(self, keys: KeyService, holder: str, key_id: str, check_code: str) -> dict[str, Any]:
        key, signers = self._shown(keys, key_id, check_code)
        now, challenge_id = keys.registry.clock(), secrets.token_hex(16)
        digest = _digest(key)
        challenge = hashlib.sha256(_DOMAIN + secrets.token_bytes(32) + digest).digest()
        with self._lock:
            alive = {name: item for name, item in self._open.items() if item.expires_at > now}
            mine = [name for name, item in alive.items() if item.holder == holder]
            dropped = set(mine[:max(0, len(mine) + 1 - _MAX_OPEN_PER_SESSION)])
            self._open = {**{name: item for name, item in alive.items() if name not in dropped},
                          challenge_id: _Open(holder, digest, challenge, now + CHALLENGE_TTL)}
        return {"challenge_id": challenge_id, "key_id": key.key_id, "expires_at": (now + CHALLENGE_TTL).isoformat(),
                "public_key": self._verifier.request_options(challenge, signers,
                                                             timeout_ms=int(CHALLENGE_TTL.total_seconds() * 1000))}

    def _taken(self, challenge_id: str, holder: str, key: KeyRecord, now: datetime) -> bytes:
        with self._lock:
            found = self._open.get(challenge_id)
            if found is None or found.holder != holder:  # another session cannot use it up either
                raise IdentityError(KEY_CHALLENGE_INVALID)
            self._open = {name: item for name, item in self._open.items() if name != challenge_id}
        if found.expires_at <= now or not secrets.compare_digest(found.key_digest, _digest(key)):
            raise IdentityError(KEY_CHALLENGE_INVALID)
        return found.challenge

    def approve(self, keys: KeyService, holder: str, key_id: str, check_code: str, challenge_id: str,
                assertion: Mapping[str, Any]) -> dict[str, Any]:
        key, signers = self._shown(keys, key_id, check_code)
        challenge = self._taken(challenge_id, holder, key, keys.registry.clock())
        try:
            signed = self._verifier.verify_assertion(assertion, challenge=challenge, credentials=signers,
                                                     user_handle=user_handle_for(OWNER))
        except PresenceError as exc:
            raise StepUpError(f"APPROVAL_PRESENCE_{exc.code}") from exc
        self._check_count(signed.credential_id, signed.sign_count)
        return keys.approved(key, signed.credential_id)

    def _check_count(self, credential_id: str, count: int) -> None:
        """Once a key has reported a counter, it must increase, over approvals and decisions together."""
        recorded = self._recorded(credential_id)
        with self._lock:
            last = max(recorded, self._counts.get(credential_id, 0))
            if last > 0 and count <= last:
                raise StepUpError("APPROVAL_PRESENCE_SIGN_COUNT_REGRESSION")
            self._counts = {**self._counts, credential_id: count}
