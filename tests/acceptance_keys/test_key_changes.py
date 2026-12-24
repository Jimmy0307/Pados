# SPDX-License-Identifier: AGPL-3.0-only
"""An active key is renamed or revoked from a browser only with an assertion of an active key, for exactly that act.

Whatever waits counts for nothing, so a browser may discard it freely, wherever it was made.
"""
from __future__ import annotations

from typing import Any

import httpx
import pytest

from pados.acceptance_keys.service import OWNER
from pados.identity.errors import IdentityError
from tests.acceptance_keys.key_support import LOCALHOST, Desk, second_browser
from tests.acceptance_keys.test_keys import code, events, shown
from tests.remote.presence_support import SoftwareAuthenticator

REVOKE: dict[str, Any] = {"action": "REVOKE"}


def new_key() -> SoftwareAuthenticator:
    return SoftwareAuthenticator(origin=LOCALHOST)


def statuses(desk: Desk) -> dict[str, object]:
    return {str(item["key_id"]): item["status"] for item in shown(desk)}


def signed(desk: Desk, key_id: str, body: dict[str, Any], **changed: Any) -> dict[str, Any]:
    issued = desk.post(f"keys/{key_id}/change/challenge", body)
    assert issued.status_code == 200, issued.text
    return {**body, "challenge_id": issued.json()["challenge_id"],
            "assertion": desk.key.assertion(issued.json()["public_key"], **changed)}


def change(desk: Desk, key_id: str, body: dict[str, Any], **changed: Any) -> httpx.Response:
    return desk.post(f"keys/{key_id}/change", signed(desk, key_id, body, **changed))


def remote_key(desk: Desk, actor: str = "owner") -> str:
    phone = SoftwareAuthenticator(rp_id="home.example", origin="https://home.example")
    return str(desk.service.hold({**phone.descriptor(), "label": "Phone"}, rp_id="home.example", actor_id=actor,
                                 place=f"REMOTE:{actor}", surface="REMOTE")["key_id"])


def test_a_session_alone_neither_revokes_nor_renames_an_active_key(desk: Desk) -> None:
    first, second = desk.confirmed(), desk.confirmed(new_key())
    thief = second_browser(desk)
    for key_id in (first, second):
        assert code(thief.post(f"keys/{key_id}/discard")) == "KEY_SIGNATURE_REQUIRED"
        assert code(thief.post(f"keys/{key_id}/rename", {"label": "x"})) == "KEY_SIGNATURE_REQUIRED"
        assert thief.post(f"keys/{key_id}/revoke").status_code in {404, 405}  # the route that asked for nothing
        assert code(change(thief, key_id, REVOKE)) == "APPROVAL_PRESENCE_CREDENTIAL_NOT_REGISTERED"
    assert set(statuses(desk).values()) == {"ACTIVE"} and {item["label"] for item in shown(desk)} == {"Laptop"}


def test_an_active_key_signs_the_revocation_and_the_new_name(desk: Desk) -> None:
    first, second = desk.confirmed(), desk.confirmed(new_key())
    renamed = change(desk, second, {"action": "RENAME", "label": "  Desk  "})
    assert renamed.status_code == 200 and renamed.json()["key"]["label"] == "Desk", renamed.text
    assert events(desk)[-1] == ("KEY_RENAMED", "SUCCEEDED", "BY_ACTIVE_KEY")
    revoked = change(desk, second, REVOKE)
    assert revoked.status_code == 200 and revoked.json()["key"]["status"] == "REVOKED", revoked.text
    assert events(desk)[-1] == ("KEY_REVOKED", "SUCCEEDED", "BY_ACTIVE_KEY")
    assert statuses(desk) == {first: "ACTIVE", second: "REVOKED"}


def test_a_key_may_sign_its_own_revocation_but_not_as_the_last_one(desk: Desk) -> None:
    first = desk.confirmed()
    refused = desk.post(f"keys/{first}/change/challenge", REVOKE)
    assert refused.status_code == 409 and code(refused) == "KEY_LAST_ACTIVE"
    second = desk.confirmed(new_key())
    assert change(desk, first, REVOKE).status_code == 200
    assert statuses(desk) == {first: "REVOKED", second: "ACTIVE"}


def test_the_signature_is_for_one_act_one_key_one_session_and_one_time(desk: Desk) -> None:
    first, second = desk.confirmed(), desk.confirmed(new_key())
    third = desk.confirmed(new_key())
    body = signed(desk, second, REVOKE)
    assert code(desk.post(f"keys/{third}/change", body)) == "KEY_CHALLENGE_INVALID"
    assert code(desk.post(f"keys/{second}/change", body)) == "KEY_CHALLENGE_INVALID"  # used up by the attempt
    body = signed(desk, second, {"action": "RENAME", "label": "Desk"})
    assert code(desk.post(f"keys/{second}/change", {**body, "action": "REVOKE", "label": None})) == "KEY_CHALLENGE_INVALID"
    body = signed(desk, second, {"action": "RENAME", "label": "Desk"})
    assert code(desk.post(f"keys/{second}/change", {**body, "label": "Other"})) == "KEY_CHALLENGE_INVALID"
    body = signed(desk, second, REVOKE)
    assert code(second_browser(desk).post(f"keys/{second}/change", body)) == "KEY_CHALLENGE_INVALID"
    desk.harness.clock.advance(121)
    assert code(desk.post(f"keys/{second}/change", body)) == "KEY_CHALLENGE_INVALID"
    assert statuses(desk) == {first: "ACTIVE", second: "ACTIVE", third: "ACTIVE"}


def test_an_approval_of_a_new_key_is_no_revocation(desk: Desk) -> None:
    desk.confirmed()
    second = desk.confirmed(new_key())
    made = desk.register(new_key()).json()["key"]
    issued = desk.approval(made["key_id"], made["check_code"]).json()
    body = {**REVOKE, "challenge_id": issued["challenge_id"], "assertion": desk.key.assertion(issued["public_key"])}
    assert code(desk.post(f"keys/{second}/change", body)) == "KEY_CHALLENGE_INVALID"


@pytest.mark.parametrize(("changed", "refusal"), [
    ({"origin": "http://localhost:9999"}, "APPROVAL_PRESENCE_ORIGIN_NOT_ALLOWED"),
    ({"user_verified": False}, "APPROVAL_PRESENCE_USER_VERIFICATION_REQUIRED"),
    ({"tamper_signature": True}, "APPROVAL_PRESENCE_SIGNATURE_INVALID")])
def test_a_wrong_assertion_changes_nothing(desk: Desk, changed: dict[str, Any], refusal: str) -> None:
    desk.confirmed()
    second = desk.confirmed(new_key())
    refused = change(desk, second, REVOKE, **changed)
    assert refused.status_code == 403 and code(refused) == refusal
    assert events(desk)[-1] == ("KEY_REVOKED", "REFUSED", refusal) and statuses(desk)[second] == "ACTIVE"


def test_the_signing_key_is_read_again_before_the_change(desk: Desk) -> None:
    first, second = desk.confirmed(), desk.confirmed(new_key())
    third = desk.confirmed(new_key())
    seen = desk.service.changeable(OWNER, second)
    signer = str(desk.key.descriptor()["credential_id"])
    desk.service.revoke(OWNER, first)  # at the terminal, after the signature was checked
    with pytest.raises(IdentityError, match="KEY_NEEDS_ACTIVE_KEY"):
        desk.service.revoke_signed(seen, signer)
    with pytest.raises(IdentityError, match="KEY_NEEDS_ACTIVE_KEY"):
        desk.service.rename_signed(seen, "Desk", signer)
    assert statuses(desk) == {first: "REVOKED", second: "ACTIVE", third: "ACTIVE"}


def test_a_change_needs_the_page_at_localhost_and_a_known_active_key(desk: Desk) -> None:
    first = desk.confirmed()
    path = f"keys/{first}/change/challenge"
    assert code(desk.post(path, REVOKE, origin="http://127.0.0.1:8088")) == "KEY_NEEDS_LOCALHOST"
    assert code(desk.post(path, {"action": "RENAME", "label": " \n "})) == "KEY_LABEL_REQUIRED"
    assert code(desk.post("keys/key_0000000000000000/change/challenge", REVOKE)) == "KEY_NOT_FOUND"
    waiting = desk.register(new_key()).json()["key"]["key_id"]
    assert code(desk.post(f"keys/{waiting}/change/challenge", REVOKE)) == "KEY_NOT_ACTIVE"


# --- waiting keys --------------------------------------------------------------------------------------------------

def test_the_page_discards_every_waiting_key_also_those_of_the_remote_console(desk: Desk) -> None:
    desk.confirmed()
    planted = second_browser(desk).register(new_key()).json()["key"]["key_id"]
    remote, other = remote_key(desk), remote_key(desk, "colleague")
    for key_id in (planted, remote, other):
        assert desk.post(f"keys/{key_id}/discard").status_code == 200
        assert events(desk)[-1] == ("KEY_REVOKED", "SUCCEEDED", "NEVER_CONFIRMED")
        assert code(desk.post(f"keys/{key_id}/discard")) == "KEY_NOT_FOUND"
    assert desk.client.get("/identity/v1/keys").json()["elsewhere"] == [] and list(statuses(desk).values()) == ["ACTIVE"]


def test_waiting_keys_of_the_remote_console_block_no_registration_here(desk: Desk) -> None:
    for _ in range(5):
        remote_key(desk)
    with pytest.raises(IdentityError, match="KEY_TOO_MANY_WAITING"):
        remote_key(desk)
    assert remote_key(desk, "colleague")
    for _ in range(5):
        assert desk.register(new_key()).status_code == 200
    assert code(desk.register(new_key())) == "KEY_TOO_MANY_WAITING"
    assert second_browser(desk).register(new_key()).status_code == 200
