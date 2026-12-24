# SPDX-License-Identifier: AGPL-3.0-only
"""Register, confirm, rename and revoke security keys. Every change is in the identity audit before it is given.

A browser session can create a key, but the key counts only after ``confirm`` at a terminal of this computer: no route
calls it. A session may take a key away, except the last one, so that a stolen session cannot lock the owner out.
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
    KEY_NOT_FOUND,
    KEY_NOT_PENDING,
    KEY_REGISTRATION_REFUSED,
    KEY_WAS_REVOKED,
    IdentityError,
)
from pados.identity.tokens import sanitize_label
from pados.acceptance_keys.registry import PENDING_TTL, KeyRecord, KeyRegistry, KeyStatus
from pados.remote.presence import PresenceError, WebAuthnPresenceVerifier, b64url_decode, user_handle_for
from pados.remote.step_up import InMemoryStepUpStore, StepUpError, StepUpService

OWNER: Final = "owner"  # one owner per installation; `pados remote init` uses the same name, so one key serves both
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
    def iso(value: datetime | None) -> str | None:
        return value.isoformat() if value else None

    shown = {"key_id": key.key_id, "label": key.label, "status": key.status.value, "synced": key.synced,
             "algorithm": _ALGORITHMS.get(key.algorithm, "UNKNOWN"), "registered_at": iso(key.registered_at),
             "confirmed_at": iso(key.confirmed_at), "revoked_at": iso(key.revoked_at)}
    if key.status is KeyStatus.ACTIVE:
        shown["revoke_command"] = revoke_command(key.key_id)
    if key.status is KeyStatus.PENDING:
        # Only the browser that made a key shows how to confirm it: nobody is led to confirm the key of another browser.
        mine = place is not None and key.registered_from == place
        shown |= {"registered_here": mine, "expires_at": iso(key.registered_at + PENDING_TTL)}
        if mine:
            shown |= {"check_code": key.check_code, "confirm_command": confirm_command(key.key_id)}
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
        """Store a public key that this process has just verified (``enrollment_descriptor``) as PENDING."""
        key = KeyRecord(key_id=f"key_{secrets.token_hex(8)}", actor_id=actor_id, rp_id=rp_id,
                        credential_id=made["credential_id"], algorithm=made["algorithm"],
                        public_key_cose=made["public_key_cose"], label=sanitize_label(made["label"]) or DEFAULT_LABEL,
                        synced=bool(made.get("backup_eligible")), registered_from=place, registered_at=self.registry.clock())
        with self.registry.changing() as keys:
            same = next((item for item in keys if item.credential_id == key.credential_id), None)
            if same is not None:
                raise self._refusal(KEY_WAS_REVOKED if same.status is KeyStatus.REVOKED else KEY_ALREADY_REGISTERED, surface)
            # One waiting key for each place: the newest one. So nobody can fill the list or hide a key among many.
            kept = tuple(item for item in keys if item.status is not KeyStatus.PENDING or item.registered_from != place)
            with self.audit.granting(_event(EventType.KEY_REGISTERED, key, surface=surface)):
                self.registry.save((*kept, key))
        return _view(key, place)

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

    # --- the terminal's side --------------------------------------------------------------------------------------
    def waiting(self, key_id: str) -> KeyRecord:
        key = _find(self.registry.load(), key_id)
        if key.status is not KeyStatus.PENDING:
            raise IdentityError(KEY_NOT_PENDING)
        return key

    def confirm(self, shown: KeyRecord, login: str) -> KeyRecord:
        """Only for the terminal command, after the person typed the check code of exactly ``shown``."""
        with self.registry.changing() as keys:
            key = _find(keys, shown.key_id)
            if key != shown or key.status is not KeyStatus.PENDING:
                raise IdentityError(KEY_NOT_PENDING)
            if sum(item.status is KeyStatus.ACTIVE and item.actor_id == key.actor_id for item in keys) >= MAX_ACTIVE:
                raise IdentityError(KEY_LIMIT)
            new = key.model_copy(update={"status": KeyStatus.ACTIVE, "confirmed_at": self.registry.clock(),
                                         "confirmed_by": login[:128]})
            with self.audit.granting(_event(EventType.KEY_CONFIRMED, new, reason="AT_TERMINAL")):
                self.registry.save(_replaced(keys, new))
        return new
