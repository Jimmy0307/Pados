# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance of sign-in and of a WebAuthn device. The issuers, people and devices here are stand-ins: never LIVE_PASS."""
from __future__ import annotations

import base64
import json
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from dataclasses import replace
from typing import Any

import pytest

from pados import config
from pados.identity.audit import read_batch
from tests.external_integrations.integrations_support import remote_document, script, write
from tests.identity.conftest import make_harness, no_database  # noqa: F401 - fixtures
from tests.identity.identity_support import CONTROL_VALUE
from tests.identity.oidc.conftest import make_oidc  # noqa: F401 - fixture
from tests.identity.oidc.oidc_harness import ENVIRON, OidcHarness

people, base = script("external_people"), script("external_evidence")


def _spooled(delivery: Any, **filters: Any) -> dict[str, Any]:
    """The audit view without PostgreSQL: the same events, read from the spool the running app writes."""
    spool = delivery._service.audit.spool
    rows = [row for path in spool.batches() for row in read_batch(path)]
    events = [{"seq": number, **row} for number, row in enumerate(rows, start=1)
              if row["event_type"] == filters["event_type"] and row["outcome"] == filters["outcome"]
              and str(row["occurred_at"]) >= filters["since"].isoformat()]
    return {"available": True, "events": events, "waiting_bytes": 0, "next_before": None}


@pytest.fixture
def world(make_oidc: Callable[..., OidcHarness], no_database: None,  # noqa: F811
          monkeypatch: pytest.MonkeyPatch) -> Iterator[OidcHarness]:
    from pados.operations import control_routes

    monkeypatch.setattr(control_routes, "identity_audit_view", _spooled)
    yield make_oidc()


def _context(world: OidcHarness, person: Callable[[], object], **changes: Any) -> Any:
    """``person`` acts while the script waits for the first time."""
    acted: list[object] = []

    def sleep(seconds: float) -> None:
        world.clock.advance(seconds)
        if not acted:
            acted.append(person())

    values = {"settings": config.get_settings(), "api": world.client(), "token": lambda: CONTROL_VALUE,
              "provider_transport": world.network.transport, "clock": world.clock, "sleep": sleep,
              "say": lambda _text: None, "environ": ENVIRON, "resolve": lambda _host: ("203.0.113.9",)}
    return base.Context(**{**values, **changes})


def _status(finding: Any) -> dict[str, tuple[str, str | None]]:
    return {item.name: (item.status, item.code) for item in finding.checks}


@pytest.mark.parametrize(("provider", "subject"), [("entra", "entra-sub-alice"), ("google", "google-sub-bob")])
def test_a_fake_issuer_is_only_simulated(world: OidcHarness, provider: str, subject: str) -> None:
    context = _context(world, lambda: world.signed_in(subject, provider))
    finding = people.oidc(context, provider_id=provider, wait_seconds=30)
    assert _status(finding) == dict.fromkeys(
        ("running_pados_is_this_version", "discovery", "signing_keys", "pados_uses_this_provider", "forged_sign_in_is_refused",
         "refusal_is_recorded", "a_person_signed_in"), ("PASS", None))
    assert finding.stand_ins == ("STAND_IN_TEST_TRANSPORT",) and base.result_of(finding) == "SIMULATED_PASS"


def test_a_sign_in_before_the_start_or_with_another_provider_does_not_count(world: OidcHarness) -> None:
    world.signed_in("entra-sub-alice", "entra")
    world.clock.advance(60)
    finding = people.oidc(_context(world, lambda: world.signed_in("google-sub-bob", "google")), provider_id="entra",
                          wait_seconds=10)
    assert _status(finding)["a_person_signed_in"] == ("FAIL", "NO_SIGN_IN_RECORDED")
    assert base.result_of(finding) == "FAIL"


def test_a_server_that_still_uses_another_provider_is_found(world: OidcHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    """The file was changed from a stand-in to the real provider, and PADOS was not restarted."""
    checked = people._provider_checks

    def moved(*arguments: Any) -> Any:
        checks, found = checked(*arguments)
        return checks, replace(found, authorization_endpoint="https://real.corp/authorize")

    monkeypatch.setattr(people, "_provider_checks", moved)
    finding = people.oidc(_context(world, lambda: world.signed_in("entra-sub-alice", "entra")), provider_id="entra", wait_seconds=10)
    assert _status(finding)["pados_uses_this_provider"] == ("FAIL", "PADOS_USES_ANOTHER_PROVIDER_RESTART_IT")
    assert "a_person_signed_in" not in _status(finding) and base.result_of(finding) == "FAIL"


def test_a_failing_provider_asks_nobody_to_sign_in(world: OidcHarness) -> None:
    said: list[str] = []
    world.entra.fail_jwks = True
    finding = people.oidc(_context(world, lambda: None, say=said.append), provider_id="entra", wait_seconds=10)
    assert list(_status(finding)) == ["running_pados_is_this_version", "discovery", "signing_keys"]
    assert base.result_of(finding) == "FAIL" and said == []


def test_what_is_not_set_up_is_named(world: OidcHarness) -> None:
    with pytest.raises(base.NotConfigured, match="PROVIDER_ENTRY_MISSING"):
        people.oidc(_context(world, lambda: None), provider_id="other", wait_seconds=1)
    with pytest.raises(base.NotConfigured, match="ENVIRONMENT_VARIABLE_NOT_SET:PADOS_OIDC_"):
        people.oidc(_context(world, lambda: None, environ={}), provider_id="entra", wait_seconds=1)
    empty = config.get_settings().model_copy(update={"identity_oidc_config": ""})
    with pytest.raises(base.NotConfigured, match="PADOS_IDENTITY_OIDC_CONFIG"):
        people.oidc(_context(world, lambda: None, settings=empty), provider_id="entra", wait_seconds=1)
    gone = config.get_settings().model_copy(update={"identity_oidc_config": "/not/there.json"})
    with pytest.raises(base.Refused, match="unreadable"):
        people.oidc(_context(world, lambda: None, settings=gone), provider_id="entra", wait_seconds=1)


# --- device -------------------------------------------------------------------------------------------------------
def _signed(origin: str) -> str:
    return base64.urlsafe_b64encode(json.dumps({"origin": origin}).encode()).decode().rstrip("=")


def _device(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, world: OidcHarness, *, origin: str,
            authenticator: str = "physical", accepted: bool = True, method: str = people.PRESENCE_METHOD) -> Any:
    remote = write(tmp_path / "remote.json", remote_document(tmp_path))
    settings = config.get_settings().model_copy(update={"remote_config": remote, "db_host": "127.0.0.1",
                                                        "db_password": "not-the-shipped-one"})
    row = {"presence_method": method, "assertion_client_data": _signed(origin), "decided_at": world.clock()}
    monkeypatch.setattr(people, "latest_acceptance", lambda _context, _since: row if accepted else None)
    return people.webauthn(_context(world, lambda: None, settings=settings), authenticator=authenticator,
                           make="Example Make", model="Example Model", wait_seconds=4)


def test_the_device_is_what_the_person_says_and_the_evidence_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                     world: OidcHarness) -> None:
    finding = _device(tmp_path, monkeypatch, world, origin="https://pados.corp-net.se")
    assert finding.statements["source"] == "stated by the person"
    assert "PADOS did not verify them" in finding.limits[0] and finding.stand_ins == ()


@pytest.mark.parametrize(("origin", "authenticator"), [
    ("https://pados.corp-net.se", "software"), ("http://localhost:8090", "physical"),
    ("https://pados.example.com", "physical"), ("", "physical")])
def test_a_software_device_or_a_test_address_is_only_simulated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                               world: OidcHarness, origin: str, authenticator: str) -> None:
    finding = _device(tmp_path, monkeypatch, world, origin=origin, authenticator=authenticator)
    assert base.result_of(finding) == "SIMULATED_PASS"


def test_no_acceptance_or_another_method_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, world: OidcHarness) -> None:
    origin = "https://pados.corp-net.se"
    assert base.result_of(_device(tmp_path, monkeypatch, world, origin=origin, accepted=False)) == "FAIL"
    assert base.result_of(_device(tmp_path, monkeypatch, world, origin=origin, method="OTHER")) == "FAIL"


def test_the_origin_is_read_from_what_the_device_signed() -> None:
    assert people.signed_origin(_signed("https://a.se")) == "https://a.se"
    assert [people.signed_origin(text) for text in ("", "%%", "e30")] == ["", "", ""]


def test_the_wait_ends(world: OidcHarness) -> None:
    before = world.clock()
    assert _context(world, lambda: None).wait_for(20, lambda: None) is None
    assert world.clock() - before == timedelta(seconds=20)
