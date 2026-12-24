# SPDX-License-Identifier: AGPL-3.0-only
"""Register, confirm, rename and revoke security keys. Every change is in the identity audit before it is given.

A browser session can create a key, but that key gives nothing by itself. The first one counts after ``confirm`` at a
terminal of this computer: no route calls it. Once a key counts, another one counts only after ``approved``: an assertion
of a key that counts already. A session may take a key away, except the last one, so that a stolen session cannot lock
the owner out.
"""
from __future__ import annotations

import secrets
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from pados.identity.audit import AuditEvent, EventType, IdentityAudit
from pados.identity.errors import (
    KEY_ALREADY_REGISTERED,
    KEY_CHALLENGE_INVALID,
    KEY_LABEL_REQUIRED,
    KEY_LAST_ACTIVE,
    KEY_LIMIT,
    KEY_NEEDS_ACTIVE_KEY,
    KEY_NOT_FOUND,
    KEY_NOT_PENDING,
    KEY_REGISTRATION_REFUSED,
    KEY_TOO_MANY_WAITING,
    KEY_WAS_REVOKED,
    IdentityError,
)
from pados.identity.tokens import sanitize_label
from pados.acceptance_keys.registry import PENDING_TTL, KeyRecord, KeyRegistry, KeyStatus
from pados.remote.presence import PresenceError, WebAuthnPresenceVerifier, b64url_decode, user_handle_for
from pados.remote.step_up import InMemoryStepUpStore, StepUpError, StepUpService

OWNER: Final = "owner"  # one owner per installation; `pados remote init` uses the same name, so one key serves both
MAX_WAITING = 5
MAX_ACTIVE = 8  # as many as one remote actor may have (pados.remote.auth)
DEFAULT_LABEL = "Security key"
_ALGORITHMS = {-7: "ES256", -257: "RS256"}


def confirm_command(key_id: str) -> str:
    return f"pados key confirm {key_id}"


def revoke_command(key_id: str) -> str:
    return f"pados key revoke {key_id}"


def _event(kind: EventType, key: KeyRecord, *, reason: str | None = None, surface: str = "LOCAL") -> AuditEvent:
    return AuditEvent(kind, reason=reason, actor_id=f"{key.actor_id}/{key.key_id}", surface=surface)


def _view(key: KeyRecord, place: str | None) -> dict[str, Any]:
    """Never the check code: whoever has a copy of the session cookie reads this too (``KeyService.hold`` gives it once)."""
    def iso(value: datetime | None) -> str | None:
        return value.isoformat() if value else None

    shown = {"key_id": key.key_id, "label": key.label, "status": key.status.value, "synced": key.synced,
             "algorithm": _ALGORITHMS.get(key.algorithm, "UNKNOWN"), "registered_at": iso(key.registered_at),
             "confirmed_at": iso(key.confirmed_at), "revoked_at": iso(key.revoked_at)}
    if key.status is KeyStatus.ACTIVE:
        shown["revoke_command"] = revoke_command(key.key_id)
    if key.status is KeyStatus.PENDING:
        shown |= {"registered_here": place is not None and key.registered_from == place,
                  "expires_at": iso(key.registered_at + PENDING_TTL)}
    return shown


def _find(keys: tuple[KeyRecord, ...], key_id: str) -> KeyRecord:
    found = next((item for item in keys if item.key_id == key_id), None)
    if found is None:
        raise IdentityError(KEY_NOT_FOUND)
    return found


def _replaced(keys: tuple[KeyRecord, ...], new: KeyRecord) -> tuple[KeyRecord, ...]:
    return tuple(new if item.key_id == new.key_id else item for item in keys)


class KeyService:
    def __init__(self, registry: KeyRegistry, audit: IdentityAudit) -> None:
        self.registry, self.audit = registry, audit
        # Only its single-use, short-lived enrolment challenges are used here; they are kept in this process.
        self._challenges = StepUpService(InMemoryStepUpStore(), None, clock=registry.clock)

    # --- the browser's side ---------------------------------------------------------------------------------------
    def listing(self, actor_id: str, rp_id: str, place: str | None) -> list[dict[str, Any]]:
        mine = [item for item in self.registry.load() if item.actor_id == actor_id and item.rp_id == rp_id]
        return [_view(item, place) for item in sorted(mine, key=lambda item: item.registered_at, reverse=True)]

    def elsewhere(self, actor_id: str, rp_id: str) -> list[dict[str, Any]]:
        """Waiting keys for another address or actor (the Remote console): the Control Center can approve them too."""
        return [{**_view(item, None), "actor_id": item.actor_id, "used_at": item.rp_id} for item in self.registry.load()
                if item.status is KeyStatus.PENDING and (item.actor_id, item.rp_id) != (actor_id, rp_id)]

    def confirm_with(self, actor_id: str, rp_id: str) -> str:
        """What lets a waiting key count now: ``TERMINAL``, ``KEY`` (one of these keys), or ``RESET`` first, because the
        only keys that count belong to another address."""
        active = [item for item in self.registry.load() if item.status is KeyStatus.ACTIVE]
        if not active:
            return "TERMINAL"
        return "KEY" if any((item.actor_id, item.rp_id) == (actor_id, rp_id) for item in active) else "RESET"

    def options(self, verifier: WebAuthnPresenceVerifier, *, actor_id: str, holder: str) -> dict[str, Any]:
        """``holder``: the session that asks. Only it can answer, once, within the lifetime of the challenge."""
        known = [item for item in self.registry.load() if item.actor_id == actor_id and item.rp_id == verifier.rp_id
                 and item.status is not KeyStatus.REVOKED]
        if sum(item.status is KeyStatus.ACTIVE for item in known) >= MAX_ACTIVE:
            raise IdentityError(KEY_LIMIT)
        challenge = self._challenges.enrollment_challenge(holder)
        return {**verifier.registration_options(challenge, actor_id=actor_id, user_handle=user_handle_for(actor_id)),
                "excludeCredentials": [{"type": "public-key", "id": item.credential_id} for item in known]}

    def register(self, verifier: WebAuthnPresenceVerifier, registration: Mapping[str, Any], challenge: object, *,
                 actor_id: str, holder: str, place: str, label: str | None, surface: str = "LOCAL") -> dict[str, Any]:
        """Keep a verified public key as PENDING. It gives nothing until a person confirms it at a terminal."""
        named = sanitize_label(label) or DEFAULT_LABEL
        try:
            taken = self._challenges.take_enrollment_challenge(holder, b64url_decode(challenge))
        except (PresenceError, StepUpError):
            raise self._refusal(KEY_CHALLENGE_INVALID, surface) from None
        try:
            made = verifier.enrollment_descriptor(registration, challenge=taken, label=named)
        except PresenceError:
            raise self._refusal(KEY_REGISTRATION_REFUSED, surface) from None
        return self.hold(made, rp_id=verifier.rp_id, actor_id=actor_id, place=place, surface=surface)

    def hold(self, made: Mapping[str, Any], *, rp_id: str, actor_id: str, place: str, surface: str) -> dict[str, Any]:
        """Store a public key that this process has just verified (``enrollment_descriptor``) as PENDING.

        Only this answer has the check code. Nothing that waits is replaced: a second registration, for example with a
        stolen session, stands beside the first one and is seen."""
        key = KeyRecord(key_id=f"key_{secrets.token_hex(8)}", actor_id=actor_id, rp_id=rp_id,
                        credential_id=made["credential_id"], algorithm=made["algorithm"],
                        public_key_cose=made["public_key_cose"], label=sanitize_label(made["label"]) or DEFAULT_LABEL,
                        synced=bool(made.get("backup_eligible")), registered_from=place, registered_at=self.registry.clock())
        with self.registry.changing() as keys:
            same = next((item for item in keys if item.credential_id == key.credential_id), None)
            if same is not None:
                raise self._refusal(KEY_WAS_REVOKED if same.status is KeyStatus.REVOKED else KEY_ALREADY_REGISTERED, surface)
            if sum(item.status is KeyStatus.PENDING for item in keys) >= MAX_WAITING:
                raise self._refusal(KEY_TOO_MANY_WAITING, surface)
            first = not any(item.status is KeyStatus.ACTIVE for item in keys)
            with self.audit.granting(_event(EventType.KEY_REGISTERED, key, surface=surface)):
                self.registry.save((*keys, key))
        return {**_view(key, place), "check_code": key.check_code,
                **({"confirm_command": confirm_command(key.key_id)} if first else {})}

    def _refusal(self, code: str, surface: str) -> IdentityError:
        self.audit.refused(AuditEvent(EventType.KEY_REGISTERED, reason=code, surface=surface))
        return IdentityError(code)

    def rename(self, actor_id: str, key_id: str, label: str, place: str) -> dict[str, Any]:
        named = sanitize_label(label)
        if named is None:
            raise IdentityError(KEY_LABEL_REQUIRED)
        with self.registry.changing() as keys:
            key = _find(tuple(item for item in keys if item.actor_id == actor_id), key_id)
            if key.status is KeyStatus.REVOKED:
                raise IdentityError(KEY_WAS_REVOKED)
            new = key.model_copy(update={"label": named})
            with self.audit.granting(_event(EventType.KEY_RENAMED, key)):
                self.registry.save(_replaced(keys, new))
        return _view(new, place)

    def revoke(self, actor_id: str, key_id: str, *, at_terminal: bool = False) -> KeyRecord:
        """Final: a revoked key can never be registered again. A key that was never confirmed is simply dropped."""
        with self.registry.changing() as keys:
            key = _find(tuple(item for item in keys if item.actor_id == actor_id), key_id)
            if key.status is KeyStatus.REVOKED:
                return key
            active = [item for item in keys if item.status is KeyStatus.ACTIVE and item.actor_id == actor_id
                      and item.rp_id == key.rp_id]
            if active == [key] and not at_terminal:
                raise IdentityError(KEY_LAST_ACTIVE)
            new = key.model_copy(update={"status": KeyStatus.REVOKED, "revoked_at": self.registry.clock()})
            waiting = key.status is KeyStatus.PENDING
            self.registry.save(tuple(item for item in keys if item.key_id != key_id) if waiting else _replaced(keys, new))
        reason = "NEVER_CONFIRMED" if waiting else "AT_TERMINAL" if at_terminal else "BY_SESSION"
        self.audit.ended(_event(EventType.KEY_REVOKED, key, reason=reason))
        return new

    def approved(self, shown: KeyRecord, signer: str) -> dict[str, Any]:
        """Only for ``KeyApproval``, after the key ``signer`` (a credential id) signed for exactly ``shown``."""
        return _view(self._activated(shown, by=None, signer=signer), None)

    def _activated(self, shown: KeyRecord, *, by: str | None, signer: str | None) -> KeyRecord:
        with self.registry.changing() as keys:
            key = _find(keys, shown.key_id)
            if key != shown or key.status is not KeyStatus.PENDING:
                raise IdentityError(KEY_NOT_PENDING)
            active = [item for item in keys if item.status is KeyStatus.ACTIVE]
            signing = next((item for item in active if signer is not None and item.credential_id == signer), None)
            if signing is None and (active or by is None):  # the terminal gives the first key only
                raise IdentityError(KEY_NEEDS_ACTIVE_KEY)
            if sum(item.actor_id == key.actor_id for item in active) >= MAX_ACTIVE:
                raise IdentityError(KEY_LIMIT)
            new = key.model_copy(update={"status": KeyStatus.ACTIVE, "confirmed_at": self.registry.clock(),
                                         "confirmed_by": signing.key_id if signing else (by or "")[:128]})
            reason = "BY_ACTIVE_KEY" if signing else "AT_TERMINAL"
            with self.audit.granting(_event(EventType.KEY_CONFIRMED, new, reason=reason)):
                self.registry.save(_replaced(keys, new))
        return new

    # --- the terminal's side --------------------------------------------------------------------------------------
    def waiting(self, key_id: str) -> KeyRecord:
        key = _find(self.registry.load(), key_id)
        if key.status is not KeyStatus.PENDING:
            raise IdentityError(KEY_NOT_PENDING)
        return key

    def all_waiting(self) -> tuple[KeyRecord, ...]:
        return tuple(item for item in self.registry.load() if item.status is KeyStatus.PENDING)

    def confirm(self, shown: KeyRecord, login: str) -> KeyRecord:
        """Only for the terminal command, after the person typed the check code of exactly ``shown``."""
        return self._activated(shown, by=login, signer=None)

    def reset(self) -> None:
        """Only for the terminal command: no key counts afterwards. Known keys stay on record as revoked."""
        with self.registry.replacing():
            try:
                keys = self.registry.load()
            except IdentityError:
                keys = ()  # damaged, deleted or open to others: nothing in it can be trusted
            now = self.registry.clock()
            kept = tuple(item if item.status is KeyStatus.REVOKED else
                         item.model_copy(update={"status": KeyStatus.REVOKED, "revoked_at": now})
                         for item in keys if item.status is not KeyStatus.PENDING)
            with self.audit.granting(AuditEvent(EventType.KEY_REVOKED, reason="REGISTRY_RESET", actor_id=OWNER)):
                self.registry.save(kept)
