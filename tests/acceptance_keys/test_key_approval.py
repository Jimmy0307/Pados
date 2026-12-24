# SPDX-License-Identifier: AGPL-3.0-only
"""Once one key counts, another one starts to count only with an assertion of a key that counts already."""
from __future__ import annotations

from typing import Any

import pytest
from typer.testing import CliRunner

from pados.acceptance_keys.service import OWNER
from pados.cli.main import app
from pados.identity import person
from pados.identity.errors import IdentityError
from tests.acceptance_keys.key_support import LOCALHOST, Desk, second_browser
from tests.acceptance_keys.test_keys import code, events, shown
from tests.remote.presence_support import SoftwareAuthenticator


def new_key() -> SoftwareAuthenticator:
    return SoftwareAuthenticator(origin=LOCALHOST)


def second(desk: Desk) -> tuple[SoftwareAuthenticator, dict[str, Any]]:
    key = new_key()
    made = desk.register(key, label="Second")
    assert made.status_code == 200, made.text
    return key, made.json()["key"]


def statuses(desk: Desk) -> dict[str, object]:
    return {str(item["key_id"]): item["status"] for item in shown(desk)}


def test_the_terminal_gives_only_the_first_key(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.acceptance_keys import cli

    monkeypatch.setattr(cli, "_service", lambda: desk.service)
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    assert desk.client.get("/identity/v1/keys").json()["confirm_with"] == "TERMINAL"
    desk.confirmed()
    _key, made = second(desk)
    assert "confirm_command" not in made and len(made["check_code"]) == 9
    assert desk.client.get("/identity/v1/keys").json()["confirm_with"] == "KEY"
    monkeypatch.setattr(person, "_typed", lambda _prompt: made["check_code"])
    refused = CliRunner().invoke(app, ["key", "confirm", made["key_id"]])
    assert refused.exit_code == 1 and "KEY_NEEDS_ACTIVE_KEY" in refused.output and "pados key reset" in refused.output
    with pytest.raises(IdentityError, match="KEY_NEEDS_ACTIVE_KEY"):
        desk.service.confirm(desk.service.waiting(made["key_id"]), "tester")
    assert statuses(desk)[made["key_id"]] == "PENDING"


def test_an_active_key_approves_exactly_the_shown_key(desk: Desk) -> None:
    first = desk.confirmed()
    key, made = second(desk)
    issued = desk.approval(made["key_id"], made["check_code"]).json()
    assert issued["key_id"] == made["key_id"] and issued["public_key"]["userVerification"] == "required"
    assert [item["id"] for item in issued["public_key"]["allowCredentials"]] == [desk.key.descriptor()["credential_id"]]
    done = desk.approve(made["key_id"], made["check_code"], desk.key)
    assert done.status_code == 200 and done.json()["key"]["status"] == "ACTIVE", done.text
    assert events(desk)[-1] == ("KEY_CONFIRMED", "SUCCEEDED", "BY_ACTIVE_KEY")
    assert next(item for item in desk.service.registry.load() if item.key_id == made["key_id"]).confirmed_by == first
    desk.key = key
    assert desk.accept().json()["outcome"] == "COMMITTED"


@pytest.mark.parametrize(("changed", "refusal"), [
    ({"origin": "http://localhost:9999"}, "APPROVAL_PRESENCE_ORIGIN_NOT_ALLOWED"),
    ({"origin": "http://127.0.0.1:8088"}, "APPROVAL_PRESENCE_ORIGIN_NOT_ALLOWED"),
    ({"rp_id": "evil.example"}, "APPROVAL_PRESENCE_RP_ID_MISMATCH"),
    ({"user_verified": False}, "APPROVAL_PRESENCE_USER_VERIFICATION_REQUIRED"),
    ({"tamper_signature": True}, "APPROVAL_PRESENCE_SIGNATURE_INVALID"),
    ({"challenge": "AAAA"}, "APPROVAL_PRESENCE_CHALLENGE_MISMATCH")])
def test_a_wrong_assertion_gives_no_key(desk: Desk, changed: dict[str, Any], refusal: str) -> None:
    desk.confirmed()
    _key, made = second(desk)
    refused = desk.approve(made["key_id"], made["check_code"], desk.key, **changed)
    assert refused.status_code == 403 and code(refused) == refusal
    assert statuses(desk)[made["key_id"]] == "PENDING"


def test_a_new_key_cannot_approve_itself(desk: Desk) -> None:
    desk.confirmed()
    key, made = second(desk)
    assert code(desk.approve(made["key_id"], made["check_code"], key)) == "APPROVAL_PRESENCE_CREDENTIAL_NOT_REGISTERED"


def test_without_an_active_key_there_is_nothing_to_sign_with(desk: Desk) -> None:
    made = desk.register().json()["key"]
    assert code(desk.approval(made["key_id"], made["check_code"])) == "KEY_NEEDS_ACTIVE_KEY"


def test_the_code_of_the_new_key_is_needed(desk: Desk) -> None:
    desk.confirmed()
    _key, made = second(desk)
    assert code(desk.approval(made["key_id"], "AAAA-AAAA")) == "KEY_CODE_WRONG"
    assert events(desk)[-1] == ("KEY_CONFIRMED", "REFUSED", "KEY_CODE_WRONG")
    # People type it in small letters and without the line.
    assert desk.approval(made["key_id"], made["check_code"].replace("-", " ").lower()).status_code == 200


def test_an_assertion_is_for_one_new_key_one_session_and_one_time(desk: Desk) -> None:
    desk.confirmed()
    _key, one = second(desk)
    _other, two = second(desk)
    issued = desk.approval(one["key_id"], one["check_code"]).json()
    signed = {"challenge_id": issued["challenge_id"], "assertion": desk.key.assertion(issued["public_key"])}
    swapped = desk.post(f"keys/{two['key_id']}/approval", {**signed, "check_code": two["check_code"]})
    assert code(swapped) == "KEY_CHALLENGE_INVALID"
    assert code(desk.post(f"keys/{one['key_id']}/approval", {**signed, "check_code": one["check_code"]})) == "KEY_CHALLENGE_INVALID"
    issued = desk.approval(one["key_id"], one["check_code"]).json()
    signed = {"challenge_id": issued["challenge_id"], "assertion": desk.key.assertion(issued["public_key"])}
    thief = second_browser(desk)
    stolen = thief.post(f"keys/{one['key_id']}/approval", {**signed, "check_code": one["check_code"]})
    assert code(stolen) == "KEY_CHALLENGE_INVALID"
    assert set(statuses(desk).values()) == {"ACTIVE", "PENDING"}


def test_a_key_that_changes_while_the_prompt_is_open_is_not_approved(desk: Desk) -> None:
    desk.confirmed()
    _key, made = second(desk)
    issued = desk.approval(made["key_id"], made["check_code"]).json()
    desk.post(f"keys/{made['key_id']}/rename", {"label": "Something else"})
    body = {"check_code": made["check_code"], "challenge_id": issued["challenge_id"],
            "assertion": desk.key.assertion(issued["public_key"])}
    assert code(desk.post(f"keys/{made['key_id']}/approval", body)) == "KEY_CHALLENGE_INVALID"


def test_a_revoked_signer_and_an_old_challenge_do_not_count(desk: Desk) -> None:
    first = desk.confirmed()
    desk.confirmed(new_key())
    _key, made = second(desk)
    issued = desk.approval(made["key_id"], made["check_code"]).json()
    desk.service.revoke(OWNER, first, at_terminal=True)
    body = {"check_code": made["check_code"], "challenge_id": issued["challenge_id"],
            "assertion": desk.key.assertion(issued["public_key"])}
    assert code(desk.post(f"keys/{made['key_id']}/approval", body)) == "APPROVAL_PRESENCE_CREDENTIAL_NOT_REGISTERED"
    signer = desk.signer()
    assert signer is not None
    issued = desk.approval(made["key_id"], made["check_code"]).json()
    desk.harness.clock.advance(121)
    body |= {"challenge_id": issued["challenge_id"], "assertion": signer.assertion(issued["public_key"])}
    assert code(desk.post(f"keys/{made['key_id']}/approval", body)) == "KEY_CHALLENGE_INVALID"


def test_a_counter_that_goes_back_approves_nothing(desk: Desk) -> None:
    desk.confirmed()
    desk.key.sign_count = 40
    issued = desk.challenge(action="REJECT").json()
    assert desk.decide(issued, desk.key.assertion(issued["public_key"]), action="REJECT").status_code == 200
    _key, made = second(desk)
    desk.key.sign_count = 5
    assert code(desk.approve(made["key_id"], made["check_code"], desk.key)) == "APPROVAL_PRESENCE_SIGN_COUNT_REGRESSION"


def test_the_approval_is_for_the_page_at_localhost_only(desk: Desk) -> None:
    desk.confirmed()
    _key, made = second(desk)
    refused = desk.post(f"keys/{made['key_id']}/approval/challenge", {"check_code": made["check_code"]}, origin="http://127.0.0.1:8088")
    assert code(refused) == "KEY_NEEDS_LOCALHOST"


def test_a_key_of_the_remote_console_is_approved_here_too(desk: Desk) -> None:
    desk.confirmed()
    phone = SoftwareAuthenticator(rp_id="home.example", origin="https://home.example")
    made = desk.service.hold({**phone.descriptor(), "label": "Phone"}, rp_id="home.example", actor_id="owner",
                             place="REMOTE:owner", surface="REMOTE")
    listed = desk.client.get("/identity/v1/keys").json()
    [waits] = listed["elsewhere"]
    assert waits["key_id"] == made["key_id"] and (waits["actor_id"], waits["used_at"]) == ("owner", "home.example")
    assert "check_code" not in waits and made["key_id"] not in {item["key_id"] for item in listed["keys"]}
    assert desk.approve(made["key_id"], made["check_code"], desk.key).status_code == 200
    assert len(desk.service.registry.active("owner", "home.example")) == 1


def test_only_a_remote_key_counts_so_the_way_is_a_reset(desk: Desk) -> None:
    phone = SoftwareAuthenticator(rp_id="home.example", origin="https://home.example")
    made = desk.service.hold({**phone.descriptor(), "label": "Phone"}, rp_id="home.example", actor_id="owner",
                             place="REMOTE:owner", surface="REMOTE")
    desk.service.confirm(desk.service.waiting(made["key_id"]), "tester")
    assert desk.client.get("/identity/v1/keys").json()["confirm_with"] == "RESET"
