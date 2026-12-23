# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance of what a person does: sign-in with a company or Google account, and approval with a WebAuthn device."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta
from typing import Any, Final
from urllib.parse import parse_qs, urlsplit

import httpx
from external_evidence import (
    STAND_IN_TRANSPORT,
    Check,
    Context,
    Finding,
    NotConfigured,
    Refused,
    check,
    server_version,
)
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from pados.config import lane_settings
from pados.db.engine import session_scope
from pados.external_integrations.checks import sign_in_entries, webauthn_entries
from pados.external_integrations.model import Entry, State
from pados.identity.audit import WINDOW
from pados.identity.errors import OIDC_STATE_INVALID
from pados.identity.oidc.config import ProviderConfig, load_oidc_config
from pados.identity.oidc.errors import OidcFailure
from pados.identity.oidc.provider import Discovery, ProviderClient, build_http_client

PRESENCE_METHOD: Final = "WEBAUTHN_USER_VERIFICATION"
STAND_IN_AUTHENTICATOR: Final = "STAND_IN_SOFTWARE_AUTHENTICATOR"
_AUDIT = "/control/operations/identity-audit"
_CLOCK_SLACK = timedelta(seconds=2)


def require_configured(entries: tuple[Entry, ...]) -> None:
    """The same reading as the External integrations page. A refused configuration is a failure, not a gap."""
    for entry in entries:
        if entry.state is State.INVALID:
            raise Refused(":".join(part for part in (entry.code, entry.reason) if part))
        if entry.state is State.NOT_CONFIGURED:
            raise NotConfigured(*(f"{item.code}:{item.name}" if item.name else item.code for item in entry.missing))


# --- sign-in ------------------------------------------------------------------------------------------------------
def _provider(context: Context, provider_id: str) -> ProviderConfig:
    settings = context.settings
    try:
        config = load_oidc_config(settings.identity_oidc_config, settings.identity_origins)
    except OidcFailure as error:
        raise Refused(f"{error.code}:{error.reason}") from None
    if config is None:
        raise NotConfigured("SETTING_NOT_SET:PADOS_IDENTITY_OIDC_CONFIG")
    provider = next((item for item in config.providers if item.id == provider_id), None)
    if provider is None:
        raise NotConfigured("PROVIDER_ENTRY_MISSING")
    entries = sign_in_entries(settings, provider.kind, context.environ)
    require_configured(tuple(item for item in entries if item.entry_id == provider_id) or entries)
    return provider


def _provider_checks(context: Context, provider: ProviderConfig) -> tuple[list[Check], Discovery | None]:
    """Discovery and keys with the product's own client, which refuses another issuer and any address without HTTPS."""
    with build_http_client(context.provider_transport) as http:
        client = ProviderClient(provider, http, context.clock)
        try:
            found = client.discovery()
        except OidcFailure as error:
            return [Check("discovery", "FAIL", f"{error.code}:{error.reason}")], None
        discovery = check("discovery", True, "", issuer_host=urlsplit(provider.discovery_issuer).hostname)
        try:
            keys = len(client.published_key_ids())
        except OidcFailure as error:
            return [discovery, Check("signing_keys", "FAIL", f"{error.code}:{error.reason}")], found
    return [discovery, check("signing_keys", keys > 0, "NO_USABLE_SIGNING_KEY", usable_keys=keys)], found


def _events(context: Context, outcome: str, since: datetime) -> list[dict[str, Any]]:
    view = context.call("GET", _AUDIT, params={"event_type": "SSO_SIGN_IN", "outcome": outcome, "limit": "200",
                                               "since": since.isoformat()})
    return list(view["events"]) if view.get("available") else []


def _refused_attempt(context: Context, provider_id: str) -> list[Check]:
    """A callback nobody started. PADOS must send it back with a closed code, without a session, and record it."""
    path = f"/identity/v1/oidc/{provider_id}/callback"
    try:
        answer = context.api.get(path, params={"state": "acceptance-forged-state", "code": "none"},
                                 follow_redirects=False)
    except httpx.HTTPError:
        return [Check("forged_sign_in_is_refused", "FAIL", "PADOS_NOT_REACHABLE")]
    reason = parse_qs(urlsplit(answer.headers.get("location", "")).query).get("sso_error", [""])[0]
    gives_session = any("session" in name and value for name, value in answer.cookies.items())
    refused = answer.status_code == 302 and reason == OIDC_STATE_INVALID and not gives_session
    # PADOS joins equal refusals for WINDOW, so the entry of this one may have started that much earlier.
    since = context.clock() - WINDOW - _CLOCK_SLACK
    recorded = context.wait_for(10, lambda: next(
        (event for event in _events(context, "REFUSED", since) if event["reason"] == OIDC_STATE_INVALID), None))
    return [check("forged_sign_in_is_refused", refused, "FORGED_SIGN_IN_NOT_REFUSED", http_status=answer.status_code),
            check("refusal_is_recorded", recorded is not None, "REFUSAL_NOT_IN_AUDIT",
                  joined_with_equal_refusals_of_minutes=int(WINDOW.total_seconds() // 60))]


def _same_provider(context: Context, provider: ProviderConfig, found: Discovery) -> Check:
    """The running PADOS read its configuration when it started: does it send people to the provider that was checked?"""
    try:
        answer = context.api.get(f"/identity/v1/oidc/{provider.id}/start", follow_redirects=False)
    except httpx.HTTPError:
        return Check("pados_uses_this_provider", "FAIL", "PADOS_NOT_REACHABLE")
    sent, wanted = urlsplit(answer.headers.get("location", "")), urlsplit(found.authorization_endpoint)
    same = answer.status_code in {302, 303, 307} and (sent.scheme, sent.netloc, sent.path) == (wanted.scheme, wanted.netloc, wanted.path)
    return check("pados_uses_this_provider", same, "PADOS_USES_ANOTHER_PROVIDER_RESTART_IT")


def _sign_in(context: Context, provider: ProviderConfig, wait_seconds: float) -> Check:
    start = context.clock() - _CLOCK_SLACK
    address = urlsplit(provider.redirect_uri)
    context.say("Now sign in as a person in the actor file. Open this address in a browser:\n"
                f"  {address.scheme}://{address.netloc}/identity/v1/oidc/{provider.id}/start\n"
                f"Waiting up to {wait_seconds:.0f} seconds ...")
    event = context.wait_for(wait_seconds, lambda: next(
        (row for row in _events(context, "SUCCEEDED", start) if row["provider_id"] == provider.id), None))
    if event is None:
        return Check("a_person_signed_in", "FAIL", "NO_SIGN_IN_RECORDED")
    return check("a_person_signed_in", True, "", occurred_at=str(event["occurred_at"]), audit_seq=event["seq"])


def oidc(context: Context, *, provider_id: str, wait_seconds: float) -> Finding:
    provider = _provider(context, provider_id)
    version = server_version(context)
    found, discovery = _provider_checks(context, provider)
    urls = [provider.discovery_issuer]
    if discovery is not None:
        urls += [discovery.authorization_endpoint, discovery.token_endpoint, discovery.jwks_uri]
    doubles = context.stand_ins(urls) + ((STAND_IN_TRANSPORT,) if context.provider_transport is not None else ())
    checks = [version, *found]
    if all(item.status == "PASS" for item in checks):  # nobody is asked to sign in when that cannot work
        assert discovery is not None
        checks.append(_same_provider(context, provider, discovery))
    if all(item.status == "PASS" for item in checks):
        checks += [*_refused_attempt(context, provider_id), _sign_in(context, provider, wait_seconds)]
    issuer_host = urlsplit(provider.discovery_issuer).hostname
    return Finding(tuple(checks), doubles, {"provider": provider.id, "kind": provider.kind, "issuer_host": issuer_host},
                   limits=("One sign-in of one person and one refused attempt. Other people, groups and access rules of "
                           "the provider were not tested.",))


# --- approval with a device ---------------------------------------------------------------------------------------
_ACCEPTED = text("""
    SELECT c.presence_method, c.assertion_client_data, d.decided_at
    FROM result_acceptance_decisions d JOIN approval_step_up_challenges c ON c.proof_id = d.proof_id
    WHERE d.decision = 'APPROVE' AND c.action = 'APPROVE' AND c.status = 'CONSUMED'
      AND c.verified_at >= :since AND d.decided_at >= :since
    ORDER BY d.decided_at DESC LIMIT 1""")


def latest_acceptance(context: Context, since: datetime) -> dict[str, Any] | None:
    """The newest accepted result that a device confirmed after ``since``. Reads only."""
    settings = lane_settings(context.settings, context.settings.operational_database_name)
    try:
        with session_scope(settings) as session:
            row = session.execute(_ACCEPTED, {"since": since}).mappings().first()
    except SQLAlchemyError:
        raise Refused("DATABASE_UNAVAILABLE") from None
    return dict(row) if row is not None else None


def signed_origin(client_data: str) -> str:
    """The web address the browser signed for. Empty (and so a stand-in) when it cannot be read."""
    try:
        document = json.loads(base64.urlsafe_b64decode(client_data + "=" * (-len(client_data) % 4)))
        return str(document["origin"])
    except (ValueError, KeyError, TypeError):
        return ""


def webauthn(context: Context, *, authenticator: str, make: str, model: str, wait_seconds: float) -> Finding:
    require_configured(webauthn_entries(context.settings))
    start = context.clock() - _CLOCK_SLACK
    context.say("Now accept one waiting result in the Remote console and confirm it with your device.\n"
                f"Waiting up to {wait_seconds:.0f} seconds ...")
    row = context.wait_for(wait_seconds, lambda: latest_acceptance(context, start))
    statements = {"authenticator": authenticator, "device_make": make, "device_model": model,
                  "source": "stated by the person"}
    limits = ("PADOS does not check the device's attestation. That the device is a physical one, its make and its "
              "model are stated by the person; PADOS did not verify them.",)
    if row is None:
        return Finding((Check("a_result_was_accepted_with_the_device", "FAIL", "NO_ACCEPTANCE_RECORDED"),),
                       statements=statements, limits=limits)
    origin = signed_origin(str(row["assertion_client_data"]))
    software = (STAND_IN_AUTHENTICATOR,) if authenticator != "physical" else ()
    checks = (
        check("a_result_was_accepted_with_the_device", True, "", decided_at=row["decided_at"].isoformat()),
        check("the_person_was_verified", row["presence_method"] == PRESENCE_METHOD, "PRESENCE_METHOD_DIFFERS",
              presence_method=str(row["presence_method"])))
    return Finding(checks, context.stand_ins([origin]) + software, {"origin_host": urlsplit(origin).hostname},
                   statements, limits)
