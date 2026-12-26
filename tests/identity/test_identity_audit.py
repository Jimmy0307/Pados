# SPDX-License-Identifier: AGPL-3.0-only
"""What is recorded, what happens when it cannot be recorded, and that outsiders cannot fill the disk with it."""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from pados.config import Settings
from pados.identity import audit as audit_module
from pados.identity.actor_sessions import ActorSessions
from pados.identity.audit import AuditEvent, EventType, IdentityAudit, Spool, read_batch
from pados.identity.audit_store import expired_sessions
from pados.identity.errors import IdentityError
from pados.identity.sessions import MAX_ACTIVE_DEVICES, IdentityService
from pados.identity.store import IdentityStore
from pados.identity.tokens import digest
from pados.lifecycle import durable
from tests.windows_links import create_link_or_skip


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 23, 8, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def service(tmp_path: Path, clock: Clock) -> IdentityService:
    settings = Settings(_env_file=None, PADOS_IDENTITY_SESSIONS_ENABLED=True)
    return IdentityService(settings, store=IdentityStore(tmp_path / "identity"), clock=clock)


def _rows(audit: IdentityAudit) -> list[dict[str, object]]:
    return [row for path in audit.spool.batches() for row in read_batch(path)]


def _short(audit: IdentityAudit) -> list[tuple[object, ...]]:
    return [(row["event_type"], row["outcome"], row["reason"], row["occurrences"]) for row in _rows(audit)]


def _no_spool(*_: object, **__: object) -> None:
    raise OSError("disk full")


def test_the_life_of_a_device_is_recorded_without_any_secret(service: IdentityService) -> None:
    code = service.mint_pairing_code("Desk").code
    paired = service.pair(code, "Desk", None)
    service.logout(service.resolve(paired.session_id))
    service.revoke_device(paired.device.device_id)
    rows = _rows(service.audit)
    assert [(row["event_type"], row["reason"]) for row in rows] == [
        ("PAIRING_CODE_CREATED", None), ("DEVICE_PAIRED", None), ("SESSION_CREATED", None),
        ("SESSION_REVOKED", "LOGOUT"), ("DEVICE_REVOKED", "OPERATOR")]
    text = json.dumps(rows)
    assert code not in text and paired.session_id not in text and digest(paired.session_id) not in text
    assert paired.csrf_token not in text and "Desk" not in text
    assert {row["subject_id"] for row in rows[1:]} == {paired.device.device_id}


def test_replaced_and_displaced_sessions_are_recorded(service: IdentityService, clock: Clock) -> None:
    first = service.pair(service.mint_pairing_code(None).code, None, None)
    clock.now += timedelta(seconds=1)  # the oldest device is the one that goes
    service.pair(service.mint_pairing_code(None).code, None, first.session_id)
    for _ in range(MAX_ACTIVE_DEVICES - 1):
        clock.now += timedelta(seconds=1)
        service.pair(service.mint_pairing_code(None).code, None, None)
    reasons = [(row["event_type"], row["reason"]) for row in _rows(service.audit) if row["reason"]]
    assert reasons == [("SESSION_REVOKED", "REPAIRED"), ("DEVICE_REVOKED", "DEVICE_LIMIT")]


def test_actor_sessions_are_recorded(service: IdentityService) -> None:
    sessions = ActorSessions(service)

    def issue(old: str | None) -> str:
        return sessions.issue(actor_id="owner", provider_id="google", issuer="https://issuer.test", subject="123",
                              presented_session_id=old).session_id

    second = issue(issue(None))
    sessions.logout(sessions.resolve(second))
    assert [(row["event_type"], row["reason"]) for row in _rows(service.audit)] == [
        ("SSO_SIGN_IN", None), ("SESSION_CREATED", None), ("SSO_SIGN_IN", None), ("SESSION_CREATED", None),
        ("SESSION_REVOKED", "SIGNED_IN_AGAIN"), ("SESSION_REVOKED", "LOGOUT")]


@pytest.mark.parametrize("kind", ["device", "actor"])
def test_two_logouts_at_the_same_time_are_one_logout(service: IdentityService, clock: Clock, kind: str) -> None:
    """Both requests resolved the session before the first of them ended it."""
    if kind == "device":
        paired = service.pair(service.mint_pairing_code(None).code, None, None)
        one, two = service.resolve(paired.session_id), service.resolve(paired.session_id)
        service.logout(one)
        ended = service.store.load()
        clock.now += timedelta(seconds=5)
        service.logout(two)
    else:
        sessions = ActorSessions(service)
        issued = sessions.issue(actor_id="owner", provider_id="google", issuer="https://issuer.test", subject="123",
                                presented_session_id=None).session_id
        first, second = sessions.resolve(issued), sessions.resolve(issued)
        sessions.logout(first)
        ended = service.store.load()
        clock.now += timedelta(seconds=5)
        sessions.logout(second)
    assert [row["event_type"] for row in _rows(service.audit)].count("SESSION_REVOKED") == 1
    assert service.store.load() == ended  # and the time of the first one stays


def test_access_is_not_given_when_it_cannot_be_recorded(service: IdentityService, monkeypatch: pytest.MonkeyPatch) -> None:
    code = service.mint_pairing_code(None).code
    before = service.store.load()
    with monkeypatch.context() as patch:
        patch.setattr(service.audit.spool, "append", _no_spool)
        for grant in (lambda: service.mint_pairing_code(None), lambda: service.pair(code, None, None),
                      lambda: ActorSessions(service).issue(actor_id="a", provider_id="p", issuer="https://i.test",
                                                           subject="s", presented_session_id=None)):
            with pytest.raises(IdentityError, match="^IDENTITY_AUDIT_UNAVAILABLE$"):
                grant()
        assert service.store.load() == before
    service.pair(code, None, None)  # the code was not used up


def test_ending_access_is_never_blocked(service: IdentityService, monkeypatch: pytest.MonkeyPatch) -> None:
    one = service.pair(service.mint_pairing_code(None).code, None, None)
    two = service.pair(service.mint_pairing_code(None).code, None, None)
    dropped: list[str] = []
    monkeypatch.setattr(audit_module.METRICS, "inc", lambda name, labels: dropped.append(labels["event_type"]))
    monkeypatch.setattr(service.audit.spool, "append", _no_spool)
    service.logout(service.resolve(one.session_id))
    assert service.revoke_device(two.device.device_id).revoked_at is not None
    for paired in (one, two):
        with pytest.raises(IdentityError, match="^SESSION_REVOKED$"):
            service.resolve(paired.session_id)
    with pytest.raises(IdentityError, match="^PAIRING_CODE_INVALID$"):
        service.pair("WRONG123", None, None)
    assert dropped == ["SESSION_REVOKED", "DEVICE_REVOKED", "SESSION_REVOKED", "DEVICE_PAIRED"]


def test_a_grant_that_fails_afterwards_is_taken_back(service: IdentityService, monkeypatch: pytest.MonkeyPatch) -> None:
    code = service.mint_pairing_code(None).code
    monkeypatch.setattr(service.store, "save", _no_spool)
    with pytest.raises(OSError):
        service.pair(code, None, None)
    assert [row[:3] for row in _short(service.audit)][-2:] == [("DEVICE_PAIRED", "FAILED", "NOT_COMPLETED"),
                                                              ("SESSION_CREATED", "FAILED", "NOT_COMPLETED")]


def test_repeated_refusals_become_one_number_per_window(tmp_path: Path, clock: Clock) -> None:
    audit = IdentityAudit(tmp_path / "identity", clock=clock)
    for number in range(10_000):
        audit.refused(AuditEvent(EventType.REMOTE_SIGN_IN, reason="REMOTE_AUTH_INVALID", actor_id=f"made-up-{number}"))
    assert len(_rows(audit)) == 1
    clock.now += timedelta(minutes=11)
    audit.settle()
    audit.refused(AuditEvent(EventType.REMOTE_SIGN_IN, reason="REMOTE_AUTH_REQUIRED"))
    assert _short(audit)[1:] == [("REMOTE_SIGN_IN", "REFUSED", "REMOTE_AUTH_INVALID", 9999),
                                 ("REMOTE_SIGN_IN", "REFUSED", "REMOTE_AUTH_REQUIRED", 1)]


def test_refusals_cannot_take_the_room_of_grants(tmp_path: Path, clock: Clock) -> None:
    audit = IdentityAudit(tmp_path / "identity", clock=clock, spool=Spool(tmp_path / "identity", limit=20_000))
    for _ in range(200):
        audit.refused(AuditEvent(EventType.DEVICE_PAIRED, reason="PAIRING_CODE_INVALID"))
        clock.now += timedelta(minutes=11)
    assert audit.spool.pending_bytes() <= 10_000
    audit.granted(AuditEvent(EventType.PAIRING_CODE_CREATED))
    with pytest.raises(IdentityError):
        for _ in range(200):
            audit.granted(AuditEvent(EventType.PAIRING_CODE_CREATED))
    assert audit.spool.pending_bytes() <= 20_000


def test_a_cut_off_line_is_counted_and_the_rest_is_kept(tmp_path: Path) -> None:
    audit = IdentityAudit(tmp_path / "identity")
    audit.granted(AuditEvent(EventType.PAIRING_CODE_CREATED))
    with (audit.spool.directory / "events.jsonl").open("ab") as handle:
        handle.write(b'{"event_id": "0')
    path = audit.spool.batches()[0]
    rows = read_batch(path)
    assert [(row["event_type"], row["occurrences"]) for row in rows] == [("PAIRING_CODE_CREATED", 1), ("AUDIT_SPOOL_DAMAGED", 1)]
    assert read_batch(path)[1]["event_id"] == rows[1]["event_id"]


def test_a_cut_off_line_does_not_swallow_the_next_grant(tmp_path: Path) -> None:
    audit = IdentityAudit(tmp_path / "identity")
    audit.granted(AuditEvent(EventType.PAIRING_CODE_CREATED))
    with (audit.spool.directory / "events.jsonl").open("ab") as handle:
        handle.write(b'{"event_id": "0')
    audit.granted(AuditEvent(EventType.DEVICE_PAIRED))
    assert [row["event_type"] for row in read_batch(audit.spool.batches()[0])] == [
        "PAIRING_CODE_CREATED", "DEVICE_PAIRED", "AUDIT_SPOOL_DAMAGED"]


def test_sessions_that_end_by_themselves_are_found_once_each(service: IdentityService, clock: Clock) -> None:
    paired = service.pair(service.mint_pairing_code(None).code, None, None)
    assert expired_sessions(service, service.store.load()) == []
    clock.now += service.idle_timeout
    found = expired_sessions(service, service.store.load())
    assert [(event.reason, event.device_id, event.occurred_at) for event in found] == [
        ("IDLE", paired.device.device_id, clock.now)]
    clock.now += timedelta(days=1)
    assert [event.event_id for event in expired_sessions(service, service.store.load())] == [found[0].event_id]
    service.settings = service.settings.model_copy(update={"control_api_token_hash": "0" * 64})
    assert expired_sessions(service, service.store.load())[0].reason == "CONTROL_TOKEN_CHANGED"
    service.revoke_device(paired.device.device_id)
    assert expired_sessions(service, service.store.load()) == []


@pytest.mark.parametrize("value", ["raw-session-id-of-a-caller", "ABCDEF012345", "0123456789ab\n", ""])
def test_only_a_short_hash_is_written_as_the_session(tmp_path: Path, value: str) -> None:
    audit = IdentityAudit(tmp_path / "identity")
    audit.granted(AuditEvent(EventType.SESSION_CREATED, session_ref=value),
                  AuditEvent(EventType.SESSION_CREATED, session_ref="0123456789ab"))
    assert [row["session_ref"] for row in _rows(audit)] == [None, "0123456789ab"]


@pytest.mark.parametrize("hard", [False, True])
def test_a_link_in_the_place_of_the_spool_file_is_refused(tmp_path: Path, hard: bool) -> None:
    audit, outside = IdentityAudit(tmp_path / "identity"), tmp_path / "outside.txt"
    audit.granted(AuditEvent(EventType.PAIRING_CODE_CREATED))
    active = audit.spool.directory / "events.jsonl"
    active.unlink()
    outside.write_bytes(b"")
    if hard:
        os.link(outside, active)
    else:
        create_link_or_skip(outside, active, directory=False)
    with pytest.raises(IdentityError, match="^IDENTITY_AUDIT_UNAVAILABLE$"):
        audit.granted(AuditEvent(EventType.PAIRING_CODE_CREATED))
    assert outside.read_bytes() == b""


def test_a_new_spool_file_and_a_new_batch_are_durable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    audit, flushed = IdentityAudit(tmp_path / "identity"), list[tuple[str, int]]()

    def flush(path: Path) -> None:
        flushed.append((path.name, len(list(path.glob("*.jsonl")))))

    monkeypatch.setattr(durable, "_flush", flush)
    audit.granted(AuditEvent(EventType.PAIRING_CODE_CREATED))
    assert flushed == [(tmp_path.name, 0), ("identity", 0), ("audit", 1)]
    audit.granted(AuditEvent(EventType.PAIRING_CODE_CREATED))  # no new name, so nothing to flush but the file
    assert len(flushed) == 3
    assert len(audit.spool.batches()) == 1 and flushed[3:] == [("audit", 1)]


def test_refused_controls_are_counted_for_each_signed_in_actor(tmp_path: Path, clock: Clock) -> None:
    audit = IdentityAudit(tmp_path / "identity", clock=clock)
    for actor in ("watcher", "guest", "watcher", "watcher", "guest"):
        audit.refused(AuditEvent(EventType.REMOTE_JOB_CONTROL, reason="REMOTE_JOB_CONTROL_NOT_ALLOWED", actor_id=actor))
    audit.settle(everything=True)
    assert [(row["subject_id"], row["occurrences"]) for row in _rows(audit)] == [
        ("watcher", 1), ("guest", 1), ("watcher", 2), ("guest", 1)]
