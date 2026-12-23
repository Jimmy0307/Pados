# SPDX-License-Identifier: AGPL-3.0-only
"""Secret-like values in every shape PADOS reports about itself. Fixtures are joined so the source holds no real shape."""
from __future__ import annotations

import json
import time

import pytest

from pados.execution.context import redact as context_redact
from pados.operability.redaction import (
    MAX_TEXT, REDACTED, holds_secret, is_secret_name, redact_event, redact_exception, redact_text, redact_value,
)

S = "Zq7" + "xK9mW2vB4nR8tL1p"  # the part that must never appear
KEY_BEGIN = "-----BEGIN " + "RSA PRIVATE KEY-----"  # in two parts: the secret scan reads this file too
JWT = "eyJ" + "hbGciOiJub25l" + "." + S + "." + S


@pytest.mark.parametrize("text", [
    f"password={S}", f"password: {S}", f'"password": "{S}"', f"'client_secret': '{S} with spaces'",
    json.dumps(json.dumps({"api_key": S})), f"PADOS_DB_PASSWORD={S}", f"x-pados-control-token: {S}",
    f"Authorization: Basic {S}", f"authorization: Digest username=a, response={S}", f"Bearer {S}", f"Cookie: a=b; sid={S}",
    f"Set-Cookie: session={S}; HttpOnly", "sk-" + S, "ghp_" + S, "github_pat_" + S, "xoxb-" + S, JWT,
    f"postgresql+psycopg://pados:{S}@127.0.0.1:5432/pados", f"https://{S}@example.test/x",
    f"GET /identity/callback?code={S}&state={S} HTTP/1.1", f"https://s3.test/o?X-Amz-Signature={S}&a=1",
    f"{KEY_BEGIN}\n{S}\n{S}\n-----END RSA PRIVATE KEY-----", f"passphrase={S}", f"pwd = {S}",
    f"refresh-token={S}&next=1", f"recovery_key: {S}",
    f"PGPASSWORD={S}", f"MYSQL_PWD={S}", f"pados_session={S}", f"__Host-pados_actor={S}", f"pados_oidc_preauth={S}",
    f"sessionid={S}", f"pg_dump --password {S}", f"--api-key {S}", f"password=abc,{S}", f"password=abc&{S}", f"password=({S})",
    f"postgresql://u:ab/{S}@host/d", f"postgresql://u:ab@{S}@host/d",
])
def test_the_secret_goes_and_the_context_detector_agrees(text: str) -> None:
    result = redact_text(f"before {text} \nafter")
    assert S not in result and result.startswith("before") and result.endswith("after")
    assert context_redact(result) == result and redact_text(result) == result and holds_secret(text)


@pytest.mark.parametrize("text", [
    "input_tokens=512 max_tokens: 4096", "token: null", "password = none", "the passphrase was refused",
    "secret_ref=secretref://env/OPENAI_API_KEY", "http://127.0.0.1:8000/health?limit=5", "BACKUP_KEY_REFUSED",
    "sha256:" + "ab" * 32, "C:\\data\\pados\\logs", "basic setup",
    "http://127.0.0.1:8000/a?at=me@home", "f(token=None, x=1)", "pados_session_expired", "--passphrase-file key.txt",
])
def test_ordinary_text_stays_as_it_is(text: str) -> None:
    assert redact_text(text) == text


def test_names_decide_when_the_value_looks_harmless() -> None:
    for name in ("password", "dbPassword", "X-Control-Token", "clientSecret", "pairing_code", "Cookie", "id_token"):
        assert is_secret_name(name), name
    for name in ("input_tokens", "code", "error_code", "tokenizer", "secret_ref", "key", "passed", "keyboard"):
        assert not is_secret_name(name), name


def test_nested_structures_are_copied_without_their_secrets() -> None:
    value = {"request": {"headers": [("Authorization", S), (b"cookie", S.encode()), ("Accept", "x")],
                         "url": f"https://a:{S}@b.test"},
             "items": [{"name": "X-Api-Key", "value": S}, {"loc": ("body", "passphrase"), "input": S, "msg": "bad"}],
             "pairing_code": 12345678, "token": None, "password": True, "raw": f"token={S}".encode(), "count": 3,
             "set": {f"token={S}"}, f"token={S}": 1, "error": ValueError(f"password={S}")}
    result = redact_value(value)
    text = json.dumps(result)
    assert S not in text and "12345678" not in text
    assert result["token"] is None and result["password"] is True and result["count"] == 3
    assert result["request"]["headers"][2] == ["Accept", "x"] and result["items"][1]["msg"] == "bad"
    assert value["pairing_code"] == 12345678  # the original is not changed


def test_a_structure_that_contains_itself_ends() -> None:
    loop: dict[str, object] = {"password": S}
    loop["again"] = loop
    assert S not in json.dumps(redact_value(loop))


def test_exceptions_show_type_and_cause_without_the_secret() -> None:
    try:
        try:
            raise OSError(f"cannot open postgresql://u:{S}@h/d")
        except OSError as cause:
            raise RuntimeError(f"password={S} was refused") from cause
    except RuntimeError as error:
        text = redact_exception(error)
    assert S not in text and text.startswith("RuntimeError: ") and "<- OSError: cannot open" in text


def test_an_event_keeps_its_own_fields() -> None:
    event = redact_event(None, "info", {"event": f"call failed: Bearer {S}", "api_key": S, "status": 500})
    assert event == {"event": f"call failed: {REDACTED}", "api_key": REDACTED, "status": 500}


@pytest.mark.parametrize("piece", ["token=", "a:b@", "://", "eyJ", "password\"", "x-", "a_b_c_", KEY_BEGIN])
def test_long_hostile_text_is_handled_quickly(piece: str) -> None:
    started = time.perf_counter()
    result = redact_text(piece * (4 * MAX_TEXT // len(piece)))
    assert time.perf_counter() - started < 3 and len(result) <= MAX_TEXT * 3
