# SPDX-License-Identifier: AGPL-3.0-only
"""Accepting a result in the Control Center, and the ways to get around it that must fail."""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest

from pados.acceptance_keys.service import OWNER
from pados.remote.step_up import StepUpService
from tests.acceptance_keys.key_support import CANDIDATE, DIGEST, LOCALHOST, PROJECT, Desk, FakePorts, second_browser, waiting
from tests.acceptance_keys.test_keys import code
from tests.remote.presence_support import SoftwareAuthenticator


def test_a_confirmed_key_accepts_exactly_the_shown_result(desk: Desk) -> None:
    desk.confirmed()
    issued = desk.challenge()
    binding = issued.json()["binding"]
    assert (binding["candidate_id"], binding["candidate_digest"], binding["project_id"], binding["action"]) == (
        CANDIDATE, DIGEST, PROJECT, "APPROVE")
    assert issued.json()["public_key"]["userVerification"] == "required"
    done = desk.decide(issued.json(), desk.key.assertion(issued.json()["public_key"]))
    assert done.status_code == 200, done.text
    assert done.json()["outcome"] == "COMMITTED" and done.json()["presence_method"] == "WEBAUTHN_USER_VERIFICATION"
    assert desk.ports.committed == [CANDIDATE]
    [recorded] = desk.ports.recorded
    assert recorded.actor_id == OWNER and recorded.manifest_hash == DIGEST and recorded.proof_ref


def test_reject_is_the_other_decision(desk: Desk) -> None:
    desk.confirmed()
    issued = desk.challenge(action="REJECT").json()
    done = desk.decide(issued, desk.key.assertion(issued["public_key"]), action="REJECT")
    assert done.json()["outcome"] == "REJECTED" and desk.ports.committed == []


def test_without_a_confirmed_key_nothing_is_offered(desk: Desk) -> None:
    assert code(desk.challenge()) == "APPROVAL_PRESENCE_CREDENTIAL_NOT_ENROLLED"
    desk.register()  # still waiting for the terminal
    assert code(desk.challenge()) == "APPROVAL_PRESENCE_CREDENTIAL_NOT_ENROLLED"


@pytest.mark.parametrize(("changed", "refusal"), [
    ({"origin": "https://evil.example"}, "APPROVAL_PRESENCE_ORIGIN_NOT_ALLOWED"),
    ({"origin": "http://localhost:9999"}, "APPROVAL_PRESENCE_ORIGIN_NOT_ALLOWED"),
    ({"origin": "http://127.0.0.1:8088"}, "APPROVAL_PRESENCE_ORIGIN_NOT_ALLOWED"),
    ({"rp_id": "evil.example"}, "APPROVAL_PRESENCE_RP_ID_MISMATCH"),
    ({"user_verified": False}, "APPROVAL_PRESENCE_USER_VERIFICATION_REQUIRED"),
    ({"user_present": False}, "APPROVAL_PRESENCE_USER_PRESENCE_REQUIRED"),
    ({"tamper_signature": True}, "APPROVAL_PRESENCE_SIGNATURE_INVALID"),
    ({"challenge": "AAAA"}, "APPROVAL_PRESENCE_CHALLENGE_MISMATCH")])
def test_a_wrong_assertion_is_refused_and_uses_the_challenge_up(desk: Desk, changed: dict[str, object], refusal: str) -> None:
    desk.confirmed()
    issued = desk.challenge().json()
    wrong = desk.decide(issued, desk.key.assertion(issued["public_key"], **changed))  # type: ignore[arg-type]
    assert wrong.status_code == 403 and code(wrong) == refusal
    right = desk.decide(issued, desk.key.assertion(issued["public_key"]))
    assert code(right) == "APPROVAL_CHALLENGE_ALREADY_USED" and desk.ports.recorded == []


def test_a_request_from_another_page_gets_no_challenge(desk: Desk) -> None:
    desk.confirmed()
    body = {"action": "APPROVE", "candidate_digest": DIGEST}
    for origin in ("https://evil.example", "http://localhost:9999"):
        assert code(desk.post(f"results/{CANDIDATE}/challenge", body, origin=origin)) == "ORIGIN_NOT_ALLOWED"
    no_csrf = desk.client.post(f"/identity/v1/results/{CANDIDATE}/challenge", headers={"Origin": LOCALHOST}, json=body)
    assert code(no_csrf) == "CSRF_INVALID"


def test_an_assertion_is_for_one_candidate(desk: Desk) -> None:
    desk.confirmed()
    desk.ports.decisions["candidate:two"] = waiting("candidate:two", "b" * 64)
    issued = desk.challenge().json()
    signed = desk.key.assertion(issued["public_key"])
    swapped = desk.decide(issued, signed, candidate="candidate:two", digest="b" * 64)
    assert code(swapped) == "APPROVAL_CHALLENGE_TARGET_MISMATCH" and desk.ports.recorded == []


def test_two_tabs_give_one_decision(desk: Desk) -> None:
    desk.confirmed()
    first, second = desk.challenge().json(), desk.challenge().json()
    crossed = desk.decide(second, desk.key.assertion(first["public_key"]))
    assert code(crossed) == "APPROVAL_PRESENCE_CHALLENGE_MISMATCH"
    signed = desk.key.assertion(first["public_key"])
    assert desk.decide(first, signed).json()["outcome"] == "COMMITTED"
    assert code(desk.decide(first, signed)) == "RESULT_NOT_WAITING"
    assert desk.ports.committed == [CANDIDATE]


def test_what_the_page_shows_must_be_what_is_decided(desk: Desk) -> None:
    desk.confirmed()
    assert code(desk.challenge(digest="b" * 64)) == "RESULT_CHANGED"
    issued = desk.challenge().json()
    desk.ports.decisions[CANDIDATE] = waiting(digest="c" * 64)  # it changes while Windows Hello is open
    signed = desk.key.assertion(issued["public_key"])
    assert code(desk.decide(issued, signed)) == "RESULT_CHANGED"
    # Even a page that names the new digest cannot use the signature over the old one.
    assert code(desk.decide(issued, signed, digest="c" * 64)) == "APPROVAL_PROOF_CANDIDATE_DIGEST_MISMATCH"
    assert desk.ports.recorded == []


def test_an_approval_cannot_become_a_rejection(desk: Desk) -> None:
    desk.confirmed()
    issued = desk.challenge().json()
    turned = desk.decide(issued, desk.key.assertion(issued["public_key"]), action="REJECT")
    assert code(turned) == "APPROVAL_PROOF_ACTION_MISMATCH" and desk.ports.recorded == []


def test_a_stolen_session_cannot_use_the_challenge_of_another_one(desk: Desk) -> None:
    desk.confirmed()
    thief = second_browser(desk)
    issued = desk.challenge().json()
    signed = desk.key.assertion(issued["public_key"])
    assert code(thief.decide(issued, signed)) == "APPROVAL_CHALLENGE_SESSION_MISMATCH"
    own = thief.challenge().json()  # a session alone has the challenge, but no registered key to sign it with
    assert code(thief.decide(own, thief.key.assertion(own["public_key"]))) == "APPROVAL_PRESENCE_CREDENTIAL_NOT_REGISTERED"


def test_a_key_revoked_while_the_prompt_is_open_does_not_count(desk: Desk) -> None:
    key_id = desk.confirmed()
    desk.confirmed(SoftwareAuthenticator(origin=LOCALHOST))
    issued = desk.challenge().json()
    desk.service.revoke(OWNER, key_id)
    refused = desk.decide(issued, desk.key.assertion(issued["public_key"]))
    assert code(refused) == "APPROVAL_PRESENCE_CREDENTIAL_NOT_REGISTERED"


def test_a_key_revoked_between_the_check_and_the_decision_does_not_count(
        desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    key_id = desk.confirmed()
    checked = StepUpService.verify_presence

    def then_revoked(self: StepUpService, **values: object) -> dict[str, object]:
        proof = checked(self, **values)  # type: ignore[arg-type]
        desk.service.revoke(OWNER, key_id)
        return proof

    monkeypatch.setattr(StepUpService, "verify_presence", then_revoked)
    refused = desk.accept()
    assert refused.status_code == 403 and code(refused) == "APPROVAL_PROOF_KEY_REVOKED" and desk.ports.recorded == []


def test_a_counter_that_goes_back_is_a_copied_key(desk: Desk) -> None:
    desk.confirmed()
    desk.key.sign_count = 40
    issued = desk.challenge(action="REJECT").json()
    assert desk.decide(issued, desk.key.assertion(issued["public_key"]), action="REJECT").status_code == 200
    desk.key.sign_count = 5
    assert code(desk.accept()) == "APPROVAL_PRESENCE_SIGN_COUNT_REGRESSION"


def test_an_old_challenge_and_an_ended_session_are_refused(desk: Desk) -> None:
    desk.confirmed()
    issued = desk.challenge().json()
    signed = desk.key.assertion(issued["public_key"])
    desk.harness.clock.advance(121)
    assert code(desk.decide(issued, signed)) == "APPROVAL_CHALLENGE_EXPIRED"
    issued = desk.challenge().json()
    stolen = dict(desk.client.cookies)
    desk.post("logout")
    desk.client.cookies.update(stolen)
    assert code(desk.decide(issued, desk.key.assertion(issued["public_key"]))) == "SESSION_REVOKED"


def test_a_project_that_moved_on_needs_a_new_look(desk: Desk) -> None:
    desk.confirmed()
    desk.ports.scope = 4
    assert code(desk.challenge()) == "APPROVAL_SCOPE_VERSION_STALE"


def test_only_a_result_candidate_can_be_decided_here(desk: Desk) -> None:
    desk.confirmed()
    desk.ports.decisions["run-1"] = replace(waiting(), run_id="run-1", kind="PRODUCT_RUN")
    assert code(desk.challenge(candidate="run-1")) == "RESULT_NOT_WAITING"


def decided(desk: Desk) -> list[tuple[str, str | None, str]]:
    lines = (desk.harness.store_dir / "audit" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    return [(row["outcome"], row["reason"], row["subject_id"]) for row in map(json.loads, lines)
            if row["event_type"] == "RESULT_DECIDED"]


def test_the_audit_tells_the_winner_and_every_loser_apart(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.confirmed()
    desk.ports.decisions["candidate:two"] = waiting("candidate:two", "b" * 64)
    assert desk.accept().status_code == 200
    checked = StepUpService.verify_presence

    def somebody_was_faster(self: StepUpService, **values: object) -> dict[str, object]:
        proof = checked(self, **values)  # type: ignore[arg-type]
        desk.ports.decisions.clear()
        return proof

    monkeypatch.setattr(StepUpService, "verify_presence", somebody_was_faster)
    for candidate, digest in (("candidate:two", "b" * 64), (CANDIDATE, DIGEST)):
        desk.ports.decisions[candidate] = waiting(candidate, digest)
        issued = desk.challenge(candidate, digest, "REJECT").json()
        lost = desk.decide(issued, desk.key.assertion(issued["public_key"]), candidate=candidate, digest=digest, action="REJECT")
        assert code(lost) == "RESULT_NOT_WAITING"
    assert decided(desk) == [("SUCCEEDED", None, "owner/APPROVE/candidate:one"),
                             ("REFUSED", "RESULT_NOT_WAITING", "owner/REJECT/candidate:two"),
                             ("REFUSED", "RESULT_NOT_WAITING", "owner/REJECT/candidate:one")]


def _stale(_ports: FakePorts) -> Callable[..., Awaitable[dict[str, str]]]:
    async def commit(**_values: object) -> dict[str, str]:
        return {"status": "STALE_CANDIDATE"}
    return commit


def _refused(_ports: FakePorts) -> Callable[..., Awaitable[None]]:
    async def record(_binding: object) -> None:
        raise ValueError("synthetic: decided by somebody else")
    return record


@pytest.mark.parametrize(("port", "ending", "action"), [("commit", _stale, "APPROVE"), ("decide", _refused, "REJECT")])
def test_a_decision_that_was_not_stored_is_no_success(
        desk: Desk, monkeypatch: pytest.MonkeyPatch, port: str, ending: object, action: str) -> None:
    """Two people decided at the same moment: the slower one is told so, on the page and in the audit."""
    desk.confirmed()
    monkeypatch.setattr(FakePorts, port, ending)
    issued = desk.challenge(action=action).json()
    lost = desk.decide(issued, desk.key.assertion(issued["public_key"]), action=action)
    assert lost.status_code == 409 and code(lost) == "DECISION_NOT_STORED"
    assert decided(desk) == [("REFUSED", "DECISION_NOT_STORED", f"owner/{action}/candidate:one")]


def test_a_project_that_moved_on_during_the_decision_is_no_success(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.confirmed()
    current = FakePorts.current_decision
    issued = desk.challenge().json()
    consume = StepUpService.consume

    def moved(self: StepUpService, *values: object) -> object:
        spent = consume(self, *values)  # type: ignore[arg-type]
        desk.ports.scope += 1
        return spent

    monkeypatch.setattr(StepUpService, "consume", moved)
    lost = desk.decide(issued, desk.key.assertion(issued["public_key"]))
    assert lost.status_code == 409 and code(lost) == "APPROVAL_SCOPE_VERSION_STALE"
    assert current(desk.ports, CANDIDATE) is not None and desk.ports.committed == []


def test_the_audit_says_when_nobody_knows_how_a_decision_ended(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.confirmed()

    def gone(self: FakePorts) -> object:
        raise ConnectionError("synthetic")

    monkeypatch.setattr(FakePorts, "commit", gone)
    assert desk.accept().status_code == 500
    assert decided(desk) == [("FAILED", "OUTCOME_UNKNOWN", "owner/APPROVE/candidate:one")]


def test_a_made_up_candidate_is_not_repeated_in_the_audit(desk: Desk) -> None:
    desk.confirmed()
    desk.challenge(candidate="candidate:<script>")
    raw = (desk.harness.store_dir / "audit" / "events.jsonl").read_text(encoding="utf-8")
    assert "script" not in raw and "owner/APPROVE" in raw
