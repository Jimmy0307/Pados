# SPDX-License-Identifier: AGPL-3.0-only
"""Register, confirm, rename and revoke security keys. Every change is in the identity audit before it is given.

A browser session can create a key, but that key gives nothing by itself. The first one counts after ``confirm`` at a
terminal of this computer: no route calls it. Once a key counts, another one counts only after ``approved``: an assertion
of a key that counts already. The same assertion is needed to rename or revoke an active key in a browser; the last one is
revoked at a terminal only. A key that waits counts for nothing, so any paired browser may discard it.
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
    KEY_NOT_ACTIVE,
    KEY_NOT_FOUND,
    KEY_NOT_PENDING,
    KEY_REGISTRATION_REFUSED,
    KEY_SIGNATURE_REQUIRED,
    KEY_TOO_MANY_WAITING,
    KEY_WAS_REVOKED,
    IdentityError,
)
from pados.identity.tokens import sanitize_label
from pados.acceptance_keys.registry import PENDING_TTL, KeyRecord, KeyRegistry, KeyStatus
from pados.remote.presence import PresenceError, WebAuthnPresenceVerifier, b64url_decode, user_handle_for
from pados.remote.step_up import InMemoryStepUpStore, StepUpError, StepUpService

OWNER: Final = "owner"  # one owner per installation; `pados remote init` uses the same name, so one key serves both
MAX_WAITING = 5  # from one place: a paired browser, or one person of the Remote console
MAX_ACTIVE = 8  # as many as one remote actor may have (pados.remote.auth)
DEFAULT_LABEL = "Security key"
_ALGORITHMS = {-7: "ES256", -257: "RS256"}


def confirm_command(key_id: str) -> str:
    return f"pados key confirm {key_id}"


def revoke_command(key_id: str) -> str:
    return f"pados key revoke {key_id}"


def checked_label(label: str | None) -> str:
    named = sanitize_label(label)
    if named is None:
        raise IdentityError(KEY_LABEL_REQUIRED)
    return named


def _signing(keys: tuple[KeyRecord, ...], signer: str | None) -> KeyRecord | None:
    """The key that signed, if it counts at this moment."""
    return next((item for item in keys if item.status is KeyStatus.ACTIVE and item.credential_id == signer), None)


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
            if sum(item.status is KeyStatus.PENDING and item.registered_from == place for item in keys) >= MAX_WAITING:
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
        """A key that waits. A key that counts needs ``rename_signed``."""
        named = checked_label(label)
        with self.registry.changing() as keys:
            key = _find(tuple(item for item in keys if item.actor_id == actor_id), key_id)
            self._only_waiting(key)
            return _view(self._renamed(keys, key, named, reason=None), place)

    def _renamed(self, keys: tuple[KeyRecord, ...], key: KeyRecord, label: str, *, reason: str | None) -> KeyRecord:
        new = key.model_copy(update={"label": label})
        with self.audit.granting(_event(EventType.KEY_RENAMED, key, reason=reason)):
            self.registry.save(_replaced(keys, new))
        return new

    @staticmethod
    def _only_waiting(key: KeyRecord) -> None:
        if key.status is not KeyStatus.PENDING:
            raise IdentityError(KEY_WAS_REVOKED if key.status is KeyStatus.REVOKED else KEY_SIGNATURE_REQUIRED)

    def discard(self, key_id: str) -> None:
        """Drop any key that waits, also one for another address or person: nobody but its maker loses anything."""
        with self.registry.changing() as keys:
            key = _find(keys, key_id)
            self._only_waiting(key)
            self.registry.save(tuple(item for item in keys if item.key_id != key_id))
        self.audit.ended(_event(EventType.KEY_REVOKED, key, reason="NEVER_CONFIRMED"))

    def _revoked(self, keys: tuple[KeyRecord, ...], key: KeyRecord, *, reason: str) -> KeyRecord:
        new = key.model_copy(update={"status": KeyStatus.REVOKED, "revoked_at": self.registry.clock()})
        self.registry.save(_replaced(keys, new))
        self.audit.ended(_event(EventType.KEY_REVOKED, key, reason=reason))
        return new

    # --- with an assertion of a key that counts (``KeyApproval``) ---------------------------------------------------
    def changeable(self, actor_id: str, key_id: str) -> KeyRecord:
        key = _find(tuple(item for item in self.registry.load() if item.actor_id == actor_id), key_id)
        if key.status is not KeyStatus.ACTIVE:
            raise IdentityError(KEY_NOT_ACTIVE)
        return key

    def refuse_last(self, key: KeyRecord, keys: tuple[KeyRecord, ...] | None = None) -> None:
        """The last key of a person goes at a terminal only, so that nobody is locked out by a click."""
        others = (item for item in (self.registry.load() if keys is None else keys) if item.status is KeyStatus.ACTIVE
                  and (item.actor_id, item.rp_id) == (key.actor_id, key.rp_id) and item.key_id != key.key_id)
        if next(others, None) is None:
            raise IdentityError(KEY_LAST_ACTIVE)

    @staticmethod
    def _check_signed(keys: tuple[KeyRecord, ...], shown: KeyRecord, signer: str) -> None:
        if _signing(keys, signer) is None:
            raise IdentityError(KEY_NEEDS_ACTIVE_KEY)
        if _find(keys, shown.key_id) != shown or shown.status is not KeyStatus.ACTIVE:
            raise IdentityError(KEY_NOT_ACTIVE)

    def rename_signed(self, shown: KeyRecord, label: str, signer: str) -> dict[str, Any]:
        with self.registry.changing() as keys:
            self._check_signed(keys, shown, signer)
            return _view(self._renamed(keys, shown, checked_label(label), reason="BY_ACTIVE_KEY"), None)

    def revoke_signed(self, shown: KeyRecord, signer: str) -> dict[str, Any]:
        with self.registry.changing() as keys:
            self._check_signed(keys, shown, signer)
            self.refuse_last(shown, keys)
            return _view(self._revoked(keys, shown, reason="BY_ACTIVE_KEY"), None)

    def approved(self, shown: KeyRecord, signer: str) -> dict[str, Any]:
        """Only for ``KeyApproval``, after the key ``signer`` (a credential id) signed for exactly ``shown``."""
        return _view(self._activated(shown, by=None, signer=signer), None)

    def _activated(self, shown: KeyRecord, *, by: str | None, signer: str | None) -> KeyRecord:
        with self.registry.changing() as keys:
            key = _find(keys, shown.key_id)
            if key != shown or key.status is not KeyStatus.PENDING:
                raise IdentityError(KEY_NOT_PENDING)
            active = [item for item in keys if item.status is KeyStatus.ACTIVE]
            signing = _signing(keys, signer)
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
    def revoke(self, actor_id: str, key_id: str) -> KeyRecord:
        """Final, also for the last key: a revoked key can never be registered again."""
        with self.registry.changing() as keys:
            key = _find(tuple(item for item in keys if item.actor_id == actor_id), key_id)
            return key if key.status is KeyStatus.REVOKED else self._revoked(keys, key, reason="AT_TERMINAL")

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

    def reset(self, by_hand: tuple[KeyRecord, ...] = ()) -> None:
        """Only for the terminal command: no key counts afterwards. Known keys stay on record as revoked, and so do those
        that were written into the Remote console's own file (``by_hand``), which would count otherwise."""
        with self.registry.replacing():
            try:
                keys = self.registry.load()
            except IdentityError:
                keys = ()  # damaged, deleted or open to others: nothing in it can be trusted
            now = self.registry.clock()
            kept = tuple(item if item.status is KeyStatus.REVOKED else
                         item.model_copy(update={"status": KeyStatus.REVOKED, "revoked_at": now})
                         for item in keys if item.status is not KeyStatus.PENDING)
            known = {item.credential_id for item in kept}
            kept += tuple(item for item in by_hand if item.credential_id not in known)
            with self.audit.granting(AuditEvent(EventType.KEY_REVOKED, reason="REGISTRY_RESET", actor_id=OWNER)):
                self.registry.save(kept)
