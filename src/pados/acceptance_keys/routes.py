# SPDX-License-Identifier: AGPL-3.0-only
"""``/identity/v1/keys`` and ``/identity/v1/results``: only for a paired browser session, never for the control token.

No session makes a key count by itself: the first key needs ``pados key confirm`` at a terminal, and every other one an
assertion of a key that counts already (``approval``). Whatever starts or ends a WebAuthn
ceremony must come from the exact ``http://localhost:<port>`` origin that the keys belong to.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal, TypeVar

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from pados.acceptance_keys.approval import KeyApproval
from pados.acceptance_keys.local import LocalAcceptance
from pados.acceptance_keys.origins import RP_ID, key_origins, local_verifier, localhost_is_ours, own_origin
from pados.acceptance_keys.registry import KeyRegistry
from pados.acceptance_keys.service import OWNER, KeyService
from pados.config import Settings
from pados.identity import http as identity_http
from pados.identity.audit import AuditEvent, EventType, session_ref
from pados.identity.errors import IDENTITY_DISABLED, KEY_NEEDS_LOCALHOST, LOCALHOST_NAME_NOT_OURS, IdentityError
from pados.identity.sessions import ActiveSession, IdentityService
from pados.remote.intent import RemoteIntentError
from pados.remote.step_up import StepUpError

PREFIX = "/identity/v1"
_T = TypeVar("_T")
_Encoded = Annotated[str, Field(min_length=1, max_length=16384)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Registration(_Body):
    client_data_json: _Encoded
    attestation_object: _Encoded


class RegisterKey(_Body):
    registration: Registration
    challenge: Annotated[str, Field(min_length=1, max_length=128)]
    label: Annotated[str, Field(max_length=200)] = ""


class RenameKey(_Body):
    label: Annotated[str, Field(min_length=1, max_length=200)]


class ResultChallenge(_Body):
    action: Literal["APPROVE", "REJECT"]
    candidate_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Assertion(_Body):
    credential_id: _Encoded
    client_data_json: _Encoded
    authenticator_data: _Encoded
    signature: _Encoded
    user_handle: _Encoded | None = None


class KeyCode(_Body):
    check_code: Annotated[str, Field(min_length=1, max_length=20)]


class ApproveKey(KeyCode):
    challenge_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    assertion: Assertion


class ResultDecision(ResultChallenge):
    challenge_id: Annotated[str, Field(pattern=r"^[0-9a-f-]{36}$")]
    assertion: Assertion


def _call(action: Callable[[], _T]) -> _T:
    try:
        return action()
    except IdentityError as exc:
        identity_http.refuse(exc.code)


def mount_acceptance_keys(app: FastAPI, settings: Settings, *, acceptance: LocalAcceptance | None = None) -> None:
    def identity(request: Request) -> IdentityService:
        found = identity_http.service_for(request)
        if found is None or not found.enabled:
            identity_http.refuse(IDENTITY_DISABLED)
        return found

    def keys(service: IdentityService) -> KeyService:
        known = getattr(app.state, "pados_key_service", None)
        if not isinstance(known, KeyService) or known.registry.store is not service.store:
            known = KeyService(KeyRegistry(service.store, clock=service.clock), service.audit)
            app.state.pados_key_service = known
        return known

    def results(service: IdentityService) -> LocalAcceptance:
        known = getattr(app.state, "pados_local_acceptance", None) or acceptance
        if known is None:
            known = LocalAcceptance(settings, keys(service).registry)
        app.state.pados_local_acceptance = known
        return known

    def approval(service: IdentityService) -> KeyApproval:
        known = getattr(app.state, "pados_key_approval", None)
        if not isinstance(known, KeyApproval):
            known = app.state.pados_key_approval = KeyApproval(
                local_verifier(settings), lambda credential: results(service).last_sign_count(credential))
        return known

    def session(request: Request) -> tuple[IdentityService, ActiveSession]:
        service = identity(request)
        return service, identity_http.authorize_session(settings, request, service)

    def ceremony(request: Request) -> tuple[IdentityService, ActiveSession]:
        service, active = session(request)
        if request.headers.get("origin") not in key_origins(settings):
            identity_http.refuse(KEY_NEEDS_LOCALHOST)
        if not localhost_is_ours(settings.api_port):
            identity_http.refuse(LOCALHOST_NAME_NOT_OURS)
        return service, active

    @app.get(f"{PREFIX}/keys")
    def list_keys(request: Request) -> JSONResponse:
        service, active = session(request)
        listed = _call(lambda: keys(service).listing(OWNER, RP_ID, active.device.device_id))
        elsewhere = _call(lambda: keys(service).elsewhere(OWNER, RP_ID))
        return identity_http.json_no_store({"keys": listed, "elsewhere": elsewhere, "confirm_with": _call(
            lambda: keys(service).confirm_with(OWNER, RP_ID)), "origin": own_origin(settings), "rp_id": RP_ID,
                                            "localhost_ours": localhost_is_ours(settings.api_port)})

    @app.post(f"{PREFIX}/keys/registration-options")
    def registration_options(request: Request) -> JSONResponse:
        service, active = ceremony(request)
        return identity_http.json_no_store({"public_key": _call(
            lambda: keys(service).options(local_verifier(settings), actor_id=OWNER, holder=active.key))})

    @app.post(f"{PREFIX}/keys")
    def register_key(request: Request, payload: RegisterKey) -> JSONResponse:
        service, active = ceremony(request)
        return identity_http.json_no_store({"key": _call(lambda: keys(service).register(
            local_verifier(settings), payload.registration.model_dump(), payload.challenge, actor_id=OWNER,
            holder=active.key, place=active.device.device_id, label=payload.label))})

    @app.post(f"{PREFIX}/keys/{{key_id}}/rename")
    def rename_key(key_id: str, request: Request, payload: RenameKey) -> JSONResponse:
        service, active = session(request)
        return identity_http.json_no_store({"key": _call(
            lambda: keys(service).rename(OWNER, key_id, payload.label, active.device.device_id))})

    @app.post(f"{PREFIX}/keys/{{key_id}}/revoke")
    def revoke_key(key_id: str, request: Request) -> JSONResponse:
        service, _active = session(request)
        _call(lambda: keys(service).revoke(OWNER, key_id))
        return identity_http.json_no_store({"status": "ok", "key_id": key_id})

    def governed(kind: EventType, service: IdentityService, active: ActiveSession, action: Callable[[], _T]) -> _T:
        """A refusal of the decision path as its own closed code, and in the audit."""
        try:
            return action()
        except IdentityError as exc:
            service.audit.refused(AuditEvent(kind, reason=exc.code, actor_id=OWNER, session_ref=session_ref(active.key)))
            identity_http.refuse(exc.code)
        except (StepUpError, RemoteIntentError) as exc:
            service.audit.refused(AuditEvent(kind, reason=exc.code, actor_id=OWNER, session_ref=session_ref(active.key)))
            status = 403 if isinstance(exc, StepUpError) else 409
            raise HTTPException(status_code=status, detail=exc.code, headers=identity_http.NO_STORE) from exc

    def noted(kind: EventType, service: IdentityService, active: ActiveSession) -> None:
        service.audit.granted(AuditEvent(kind, actor_id=OWNER, session_ref=session_ref(active.key)))

    @app.post(f"{PREFIX}/keys/{{key_id}}/approval/challenge")
    def approval_challenge(key_id: str, request: Request, payload: KeyCode) -> JSONResponse:
        service, active = ceremony(request)
        return identity_http.json_no_store(governed(EventType.KEY_CONFIRMED, service, active, lambda: approval(
            service).challenge(keys(service), active.key, key_id, payload.check_code)))

    @app.post(f"{PREFIX}/keys/{{key_id}}/approval")
    def approve_key(key_id: str, request: Request, payload: ApproveKey) -> JSONResponse:
        service, active = ceremony(request)
        return identity_http.json_no_store({"key": governed(EventType.KEY_CONFIRMED, service, active, lambda: approval(
            service).approve(keys(service), active.key, key_id, payload.check_code, payload.challenge_id,
                             payload.assertion.model_dump(exclude_none=True)))})

    @app.post(f"{PREFIX}/results/{{candidate_id}}/challenge")
    def result_challenge(candidate_id: str, request: Request, payload: ResultChallenge) -> JSONResponse:
        service, active = ceremony(request)

        def issue() -> dict[str, Any]:
            issued = results(service).challenge(active.key, candidate_id, payload.candidate_digest, payload.action)
            noted(EventType.STEP_UP_REQUESTED, service, active)
            return issued

        return identity_http.json_no_store(governed(EventType.STEP_UP_REQUESTED, service, active, issue))

    @app.post(f"{PREFIX}/results/{{candidate_id}}/decision")
    def result_decision(candidate_id: str, request: Request, payload: ResultDecision) -> JSONResponse:
        service, active = ceremony(request)
        return identity_http.json_no_store(governed(EventType.STEP_UP_VERIFIED, service, active, lambda: results(
            service).decide(active.key, candidate_id, payload.candidate_digest, payload.action, payload.challenge_id,
                            payload.assertion.model_dump(exclude_none=True),
                            lambda: noted(EventType.STEP_UP_VERIFIED, service, active))))
