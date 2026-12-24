# SPDX-License-Identifier: AGPL-3.0-only
"""Registering, confirming, renaming and revoking security keys."""
from __future__ import annotations

import json
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pados.acceptance_keys.registry import REGISTRY_FILE, KeyRegistry, KeyStatus
from pados.acceptance_keys.service import OWNER
from pados.cli.main import app
from pados.identity import person
from pados.identity.errors import IdentityError
from tests.acceptance_keys.key_support import LOCALHOST, Desk, second_browser
from tests.identity.identity_support import TOKEN_HEADERS
from tests.remote.presence_support import SoftwareAuthenticator


def code(response: object) -> str:
    return str(response.json()["error"]["code"])  # type: ignore[attr-defined]


def shown(desk: Desk) -> list[dict[str, object]]:
    body = desk.client.get("/identity/v1/keys").json()
    assert body["origin"] == LOCALHOST
    return list(body["keys"])


def events(desk: Desk) -> list[tuple[str, str, str | None]]:
    lines = (desk.harness.store_dir / "audit" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    return [(row["event_type"], row["outcome"], row["reason"]) for row in map(json.loads, lines)
            if row["event_type"].startswith("KEY_")]


def test_a_new_key_waits_and_says_what_to_type(desk: Desk) -> None:
    made = desk.register(label="  Work\u202e laptop ")
    assert made.status_code == 200, made.text
    key = made.json()["key"]
    assert key["status"] == "PENDING" and key["label"] == "Work laptop"
    assert key["confirm_command"] == f"pados key confirm {key['key_id']}" and len(key["check_code"]) == 9
    assert desk.service.registry.active(OWNER, "localhost") == ()
    assert events(desk) == [("KEY_REGISTERED", "SUCCEEDED", None)]


def test_a_waiting_key_ends_after_ten_minutes(desk: Desk) -> None:
    key_id = desk.register().json()["key"]["key_id"]
    desk.harness.clock.advance(601)
    assert shown(desk) == []
    with pytest.raises(IdentityError, match="KEY_NOT_FOUND"):
        desk.service.waiting(key_id)


def test_the_terminal_confirms_with_the_code_of_the_page(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.acceptance_keys import cli

    monkeypatch.setattr(cli, "_service", lambda: desk.service)
    key = desk.register().json()["key"]
    alone = CliRunner().invoke(app, ["key", "confirm", key["key_id"]], input=key["check_code"] + "\n")
    assert alone.exit_code == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in alone.output
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", lambda _prompt: "AAAA-AAAA")
    wrong = CliRunner().invoke(app, ["key", "confirm", key["key_id"]])
    assert wrong.exit_code == 1 and "CONFIRMATION_MISMATCH" in wrong.output and key["check_code"] not in wrong.output
    assert desk.service.registry.active(OWNER, "localhost") == ()
    monkeypatch.setattr(person, "_typed", lambda _prompt: key["check_code"])
    done = CliRunner().invoke(app, ["key", "confirm", key["key_id"]])
    assert done.exit_code == 0, done.output
    assert [item["status"] for item in shown(desk)] == ["ACTIVE"]
    assert events(desk)[-1] == ("KEY_CONFIRMED", "SUCCEEDED", "AT_TERMINAL")
    again = CliRunner().invoke(app, ["key", "confirm", key["key_id"]])
    assert again.exit_code == 1 and "KEY_NOT_PENDING" in again.output


def test_only_the_browser_that_made_a_key_shows_how_to_confirm_it(desk: Desk) -> None:
    other = second_browser(desk)
    other.register()
    [key] = shown(desk)
    assert key["registered_here"] is False and "check_code" not in key and "confirm_command" not in key


def test_a_second_registration_never_replaces_the_waiting_one(desk: Desk) -> None:
    first = desk.register().json()["key"]
    second = desk.register(SoftwareAuthenticator(origin=LOCALHOST)).json()["key"]
    assert {item["key_id"] for item in shown(desk)} == {first["key_id"], second["key_id"]}
    assert desk.service.waiting(first["key_id"]).check_code == first["check_code"]


def test_only_the_answer_of_the_registration_has_the_code(desk: Desk) -> None:
    key_id = desk.register().json()["key"]["key_id"]
    renamed = desk.post(f"keys/{key_id}/rename", {"label": "Desk"}).json()["key"]
    for item in (*shown(desk), renamed):
        assert item["key_id"] == key_id and "check_code" not in item and "confirm_command" not in item


def test_a_stolen_cookie_neither_swaps_nor_reads_the_waiting_key(desk: Desk) -> None:
    mine = desk.register().json()["key"]
    thief = desk.harness.client("http://localhost:8088")
    thief.cookies.set("pados_session", str(desk.client.cookies.get("pados_session")))
    csrf = thief.get("/identity/v1/session").json()["csrf_token"]  # the cookie alone is enough for an ordinary session
    other = replace(desk, client=thief, csrf=csrf, key=SoftwareAuthenticator(origin=LOCALHOST))
    planted = other.register(label="Laptop").json()["key"]
    page = shown(desk)
    assert {item["key_id"] for item in page} == {mine["key_id"], planted["key_id"]}
    assert not any(planted["check_code"] in str(item) or mine["check_code"] in str(item) for item in page)


def test_the_number_of_waiting_keys_is_limited_and_none_is_lost(desk: Desk) -> None:
    made = [desk.register(SoftwareAuthenticator(origin=LOCALHOST)).json()["key"]["key_id"] for _ in range(5)]
    assert code(desk.register()) == "KEY_TOO_MANY_WAITING"
    assert {item["key_id"] for item in shown(desk)} == set(made)


def test_the_terminal_shows_who_acts_and_every_waiting_key(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.acceptance_keys import cli

    monkeypatch.setattr(cli, "_service", lambda: desk.service)
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", lambda _prompt: "no")
    first = desk.register(label="First").json()["key"]
    desk.harness.clock.advance(60)
    second = desk.register(SoftwareAuthenticator(origin=LOCALHOST), label="Second").json()["key"]
    output = CliRunner().invoke(app, ["key", "confirm", first["key_id"]]).output
    assert "Acts as:" in output and OWNER in output and "2 keys wait" in output
    for item in (first, second):
        assert item["key_id"] in output and item["registered_at"][:19] in output and item["check_code"] not in output


def test_a_key_changed_between_display_and_confirmation_is_not_confirmed(desk: Desk) -> None:
    key_id = desk.register().json()["key"]["key_id"]
    seen = desk.service.waiting(key_id)
    desk.post(f"keys/{key_id}/rename", {"label": "Something else"})
    with pytest.raises(IdentityError, match="KEY_NOT_PENDING"):
        desk.service.confirm(seen, "tester")


def test_rename_and_revoke_but_never_the_last_key_from_a_browser(desk: Desk) -> None:
    first = desk.confirmed()
    assert desk.post(f"keys/{first}/rename", {"label": "Desk"}).json()["key"]["label"] == "Desk"
    refused = desk.post(f"keys/{first}/revoke")
    assert refused.status_code == 409 and code(refused) == "KEY_LAST_ACTIVE"
    second = desk.confirmed(SoftwareAuthenticator(origin=LOCALHOST))
    assert desk.post(f"keys/{first}/revoke").status_code == 200
    assert {item["key_id"]: item["status"] for item in shown(desk)} == {first: "REVOKED", second: "ACTIVE"}
    assert desk.service.revoke(OWNER, second, at_terminal=True).status is KeyStatus.REVOKED
    assert [kind for kind, _outcome, _reason in events(desk)] == [
        "KEY_REGISTERED", "KEY_CONFIRMED", "KEY_RENAMED", "KEY_REGISTERED", "KEY_CONFIRMED", "KEY_REVOKED", "KEY_REVOKED"]


def test_a_revoked_or_known_key_cannot_be_registered_again(desk: Desk) -> None:
    key_id = desk.confirmed()
    assert code(desk.register()) == "KEY_ALREADY_REGISTERED"
    desk.service.revoke(OWNER, key_id, at_terminal=True)
    assert code(desk.register()) == "KEY_WAS_REVOKED"


def test_a_registration_answers_its_own_challenge_once(desk: Desk) -> None:
    public_key = desk.post("keys/registration-options").json()["public_key"]
    body = {"registration": desk.key.registration(public_key), "challenge": public_key["challenge"], "label": "x"}
    assert code(second_browser(desk).post("keys", body)) == "KEY_CHALLENGE_INVALID"
    assert desk.post("keys", body).status_code == 200
    assert code(desk.post("keys", body)) == "KEY_CHALLENGE_INVALID"


def test_a_registration_made_on_another_port_is_refused(desk: Desk) -> None:
    public_key = desk.post("keys/registration-options").json()["public_key"]
    made = desk.key.registration(public_key, origin="http://localhost:9999")
    refused = desk.post("keys", {"registration": made, "challenge": public_key["challenge"]})
    assert refused.status_code == 422 and code(refused) == "KEY_REGISTRATION_REFUSED"


def test_the_number_address_cannot_make_a_key_and_is_told_why(desk: Desk) -> None:
    # The Control Center itself works at both addresses; its default development origins stay without keys as well.
    for origin in ("http://127.0.0.1:8088", "http://localhost:5173"):
        assert code(desk.post("keys/registration-options", origin=origin)) == "KEY_NEEDS_LOCALHOST"


def test_a_foreign_program_on_the_same_name_stops_every_ceremony(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.acceptance_keys import routes

    monkeypatch.setattr(routes, "localhost_is_ours", lambda _port: False)
    assert code(desk.post("keys/registration-options")) == "LOCALHOST_NAME_NOT_OURS"
    assert code(desk.challenge()) == "LOCALHOST_NAME_NOT_OURS"


def test_the_control_token_makes_and_lists_no_key(desk: Desk) -> None:
    program = desk.harness.client("http://localhost:8088")
    for path in ("keys/registration-options", "keys", "results/candidate:one/challenge"):
        answer = program.post(f"/identity/v1/{path}", headers={**TOKEN_HEADERS, "Origin": LOCALHOST}, json={
            "registration": {"client_data_json": "a", "attestation_object": "a"}, "challenge": "a"} if path == "keys" else
            {"action": "APPROVE", "candidate_digest": "a" * 64} if "results" in path else None)
        assert answer.status_code == 403 and code(answer) == "SESSION_REQUIRED", (path, answer.text)
    assert program.get("/identity/v1/keys", headers=TOKEN_HEADERS).status_code == 403


@pytest.mark.parametrize("change", ["status", "public_key_cose", "seal", "garbage", "extra"])
def test_a_changed_key_file_gives_no_key(desk: Desk, change: str) -> None:
    desk.register()
    path = desk.harness.store_dir / REGISTRY_FILE
    document = json.loads(path.read_text(encoding="utf-8"))
    if change == "status":
        document["keys"][0]["status"] = "ACTIVE"  # what a program would write to skip the terminal
    elif change == "public_key_cose":
        document["keys"][0]["public_key_cose"] = SoftwareAuthenticator().descriptor()["public_key_cose"]
    elif change == "seal":
        document["seal"] = "0" * 64
    elif change == "extra":
        document["note"] = "x"
    path.write_text("{" if change == "garbage" else json.dumps(document), encoding="utf-8")
    answer = desk.client.get("/identity/v1/keys")
    assert answer.status_code == 503 and code(answer) == "KEY_REGISTRY_TAMPERED"
    assert code(desk.challenge()) == "KEY_REGISTRY_TAMPERED"


def test_reset_is_the_way_out_of_a_damaged_file(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.acceptance_keys import cli

    monkeypatch.setattr(cli, "_service", lambda: desk.service)
    desk.confirmed()
    (desk.harness.store_dir / REGISTRY_FILE).write_text("{", encoding="utf-8")
    assert CliRunner().invoke(app, ["key", "reset"]).exit_code == 1
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", lambda _prompt: "RESET")
    assert CliRunner().invoke(app, ["key", "reset"]).exit_code == 0
    assert shown(desk) == [] and desk.register().status_code == 200


def test_a_key_that_cannot_be_recorded_is_not_given(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.identity.audit import Spool

    options = desk.post("keys/registration-options").json()["public_key"]

    def full(*_args: object, **_more: object) -> None:
        raise OSError("full")

    monkeypatch.setattr(Spool, "append", full)
    refused = desk.post("keys", {"registration": desk.key.registration(options), "challenge": options["challenge"]})
    assert refused.status_code == 503 and code(refused) == "IDENTITY_AUDIT_UNAVAILABLE"
    assert KeyRegistry.at(desk.harness.store_dir, clock=desk.harness.clock).load() == ()


def test_no_ninth_key(desk: Desk) -> None:
    for _ in range(8):
        desk.confirmed(SoftwareAuthenticator(origin=LOCALHOST))
    assert code(desk.post("keys/registration-options")) == "KEY_LIMIT"


def test_the_file_can_be_replaced_while_somebody_reads_it(desk: Desk) -> None:
    key_id = desk.register().json()["key"]["key_id"]
    reader = open(desk.service.registry.path, "rb")
    timer = threading.Timer(0.2, reader.close)
    timer.start()
    try:
        desk.service.confirm(desk.service.waiting(key_id), "tester")
    finally:
        timer.join()
        reader.close()
    assert [item["status"] for item in shown(desk)] == ["ACTIVE"]


def test_a_deleted_key_file_is_no_empty_list(desk: Desk) -> None:
    desk.confirmed()
    desk.service.registry.path.unlink()
    assert code(desk.client.get("/identity/v1/keys")) == "KEY_REGISTRY_TAMPERED"


def test_reset_revokes_every_key_and_remembers_it(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.acceptance_keys import cli

    monkeypatch.setattr(cli, "_service", lambda: desk.service)
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", lambda _prompt: "RESET")
    desk.confirmed()
    desk.register(SoftwareAuthenticator(origin=LOCALHOST))
    assert CliRunner().invoke(app, ["key", "reset"]).exit_code == 0
    assert [item["status"] for item in shown(desk)] == ["REVOKED"]
    assert events(desk)[-1] == ("KEY_REVOKED", "SUCCEEDED", "REGISTRY_RESET")
    assert code(desk.register()) == "KEY_WAS_REVOKED"


def test_the_file_is_private_and_holds_no_check_code(desk: Desk, tmp_path: Path) -> None:
    from pados.identity import fs_security

    key = desk.register().json()["key"]
    path = desk.harness.store_dir / REGISTRY_FILE
    assert fs_security.problem(path) is None
    assert key["check_code"] not in path.read_text(encoding="utf-8")
