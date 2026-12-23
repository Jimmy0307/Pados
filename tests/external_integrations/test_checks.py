# SPDX-License-Identifier: AGPL-3.0-only
"""What the page says about each configuration, with real files read by the product's own loaders."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pados.config import Settings
from pados.external_integrations.checks import entries_of
from pados.external_integrations.model import State, overall
from pados.external_integrations.routes import integrations_view
from pados.external_integrations.stand_in import LOOPBACK, RESERVED, RESOLVED, UNREADABLE, stand_in
from pados.external_integrations.templates import API_VARIABLE, ENTRA_VARIABLE, GATEWAY_VARIABLE
from tests.external_integrations.integrations_support import VALUES, filled_json, remote_document, write


@pytest.fixture(autouse=True)
def _own_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("PADOS_IDENTITY_OIDC_CONFIG", "PADOS_IDENTITY_ACTORS_CONFIG", "PADOS_IDENTITY_SESSIONS_ENABLED",
                 "PADOS_REMOTE_CONFIG", "PADOS_KNOWLEDGE_MALWARE_SCANNER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PADOS_PROVIDERS_SETUP", str(tmp_path / "providers.json"))


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)


def _hardened(**values: Any) -> Settings:
    return _settings(PADOS_CONTROL_API_TOKEN_HASH="B" * 64, PADOS_DB_PASSWORD="not-the-shipped-one",
                     PADOS_DB_HOST="127.0.0.1", **values)


def _one(settings: Settings, integration_id: str, environ: dict[str, str] | None = None) -> Any:
    (entry,) = entries_of(settings, integration_id, environ or {})
    return entry


def _missing(entry: Any) -> list[tuple[str, str]]:
    return [(item.code, item.name) for item in entry.missing]


def _sign_in(tmp_path: Path, **oidc: Any) -> Settings:
    return _settings(
        PADOS_IDENTITY_SESSIONS_ENABLED=True, PADOS_IDENTITY_ORIGINS="http://127.0.0.1:8088",
        PADOS_IDENTITY_OIDC_CONFIG=write(tmp_path / "oidc.json", {**filled_json("entra", "oidc.json"), **oidc}),
        PADOS_IDENTITY_ACTORS_CONFIG=write(tmp_path / "actors.json", filled_json("entra", "actors.json")))


def test_nothing_is_configured_in_a_new_installation() -> None:
    view = integrations_view(_settings(), {})
    assert {item["integration_id"]: item["state"] for item in view["integrations"]} == dict.fromkeys(
        ("entra", "google", "gateway", "webauthn", "clamav", "corpus", "api_provider"), "NOT_CONFIGURED")
    assert all(entry["missing"] for item in view["integrations"] for entry in item["entries"])
    assert {item["live"] for item in view["integrations"]} == {"NOT_LIVE_VALIDATED"}


def test_a_sign_in_provider_is_configured_only_with_everything(tmp_path: Path) -> None:
    settings = _sign_in(tmp_path)
    assert _missing(_one(settings, "entra")) == [("ENVIRONMENT_VARIABLE_NOT_SET", ENTRA_VARIABLE)]
    ready = _one(settings, "entra", {ENTRA_VARIABLE: "value-not-shown"})
    assert ready.state is State.CONFIGURED and ready.facts["people_bound"] == 1
    assert ready.facts["tenant"] == "0f0f0f0f…"
    nobody = settings.model_copy(update={"identity_actors_config": "", "identity_sessions_enabled": False})
    assert [code for code, _ in _missing(_one(nobody, "entra", {ENTRA_VARIABLE: "x"}))] == [
        "SETTING_NOT_SET", "NOBODY_MAY_SIGN_IN"]
    assert _missing(_one(settings, "google")) == [("PROVIDER_ENTRY_MISSING", "google")]


@pytest.mark.parametrize(("change", "reason"), [
    ({"client_secret": "x"}, None), ({"schema": "other"}, None), ({"providers": [{"id": "entra"}]}, None)])
def test_a_refused_sign_in_file_has_a_code_and_a_reason_word(tmp_path: Path, change: dict[str, Any], reason: None) -> None:
    entry = _one(_sign_in(tmp_path, **change), "entra")
    assert entry.state is State.INVALID and entry.code.isupper() and entry.reason.isidentifier()


def test_a_missing_file_and_a_broken_actor_file_are_invalid(tmp_path: Path) -> None:
    gone = _settings(PADOS_IDENTITY_OIDC_CONFIG=str(tmp_path / "gone.json"))
    assert _one(gone, "google").state is State.INVALID
    settings = _sign_in(tmp_path)
    Path(settings.identity_actors_config).write_text("{", encoding="utf-8")
    entry = _one(settings, "entra", {ENTRA_VARIABLE: "x"})
    assert (entry.state, entry.entry_id) == (State.INVALID, "PADOS_IDENTITY_ACTORS_CONFIG")


def _connections(tmp_path: Path, *documents: tuple[str, object], enabled: bool = True) -> Settings:
    rows = [{"provider_id": name, "kind": "enterprise_gateway", "enabled": enabled,
             "contract_path": write(tmp_path / f"{name}.json", document)} for name, document in documents]
    setup = {"schema_version": "pados.providers.setup.v1", "revision": 1, "providers": rows}
    return _settings(PADOS_PROVIDERS_SETUP=write(tmp_path / "providers.json", setup))


def test_connections_are_told_apart_by_the_chat_format(tmp_path: Path) -> None:
    company = filled_json("gateway", "gateway-contract.json")
    company["chat"]["route"]["path"] = "/generate"
    settings = _connections(tmp_path, ("company", company), ("api", filled_json("api_provider", "api-contract.json")))
    environ = {API_VARIABLE: "k-value", GATEWAY_VARIABLE: "g-value"}
    assert [entry.entry_id for entry in entries_of(settings, "gateway", environ)] == ["company", "api"]
    api = _one(settings, "api_provider", environ)
    assert api.entry_id == "api" and api.state is State.CONFIGURED
    assert api.facts == {"host": "gateway.example.com", "stand_in": True, "may_send_text": False}
    assert _missing(_one(settings, "api_provider")) == [("ENVIRONMENT_VARIABLE_NOT_SET", API_VARIABLE)]


def test_a_refused_contract_and_a_switched_off_connection(tmp_path: Path) -> None:
    broken = _connections(tmp_path, ("bad", {"schema_version": "x", "note": "private words"}))
    for integration_id in ("gateway", "api_provider"):
        entry = _one(broken, integration_id)
        assert entry.state is State.INVALID and entry.code.isupper() and "private" not in str(entry)
    off = _connections(tmp_path, ("api", filled_json("api_provider", "api-contract.json")), enabled=False)
    assert _missing(_one(off, "api_provider", {API_VARIABLE: "x"})) == [("CONNECTION_IS_OFF", "api")]
    Path(off.providers_setup_path).write_text("[]", encoding="utf-8")
    assert _one(off, "gateway").state is State.INVALID


def test_webauthn_needs_a_person_with_a_device(tmp_path: Path) -> None:
    def of(**more: Any) -> Any:
        return _one(_hardened(PADOS_REMOTE_CONFIG=write(tmp_path / "remote.json", remote_document(tmp_path, **more))),
                    "webauthn")

    ready = of()
    assert ready.state is State.CONFIGURED and ready.facts == {"approvers": 1, "devices": 1, "stand_in": True}
    assert [code for code, _ in _missing(of(actors=[], presence=None))] == [
        "PRESENCE_NOT_SET", "NOBODY_MAY_APPROVE", "NO_DEVICE_REGISTERED"]
    assert of(bind_host="0.0.0.0").code == "WILDCARD_BIND_FORBIDDEN"  # noqa: S104 - the refused value
    assert of(presence={"rp_id": "a.example", "origins": ["https://b.example"]}).code == \
        "REMOTE_CONFIG_PRESENCE_ORIGIN_NOT_IN_RP_ID"


@pytest.mark.parametrize("text", ["{ secret-looking words", "[]", '{"bind_host": 5}', None])
def test_an_unreadable_remote_file_gives_only_a_code(tmp_path: Path, text: str | None) -> None:
    path = tmp_path / "remote.json"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    for integration_id in ("webauthn", "clamav"):
        entry = _one(_hardened(PADOS_REMOTE_CONFIG=str(path)), integration_id)
        assert entry.state is State.INVALID and entry.code.startswith("REMOTE_CONFIG_")
        assert "words" not in str(entry) and str(tmp_path) not in str(entry)


def test_the_scanner_of_each_use(tmp_path: Path) -> None:
    program = tmp_path / "clamscan.exe"
    program.touch()
    program.chmod(0o755)
    own = _one(_settings(PADOS_KNOWLEDGE_MALWARE_SCANNER=f"clamav:{program}"), "clamav")
    assert own.state is State.CONFIGURED and own.facts == {"program": "clamscan.exe"}
    remote = write(tmp_path / "remote.json", remote_document(tmp_path, malware_scanner=f"clamav:{program}"))
    both = entries_of(_settings(PADOS_REMOTE_CONFIG=remote), "clamav", {})
    assert [(entry.entry_id, entry.state) for entry in both] == [
        ("knowledge", State.CONFIGURED), ("remote_uploads", State.CONFIGURED)]
    gone = _one(_settings(PADOS_KNOWLEDGE_MALWARE_SCANNER=f"clamav:{tmp_path / 'clamdscan'}"), "clamav")
    assert gone.code == "REMOTE_CONFIG_MALWARE_SCANNER_NOT_FOUND" and str(tmp_path) not in str(gone)
    other = _one(_settings(PADOS_KNOWLEDGE_MALWARE_SCANNER="defender"), "clamav")
    assert other.code == "REMOTE_CONFIG_MALWARE_SCANNER_UNSUPPORTED"


def test_private_documents_are_never_called_configured() -> None:
    entry = _one(_settings(PADOS_KNOWLEDGE_EMBEDDING_ENABLED=False), "corpus")
    assert entry.state is State.NOT_CONFIGURED and entry.facts == {"local_model": False}
    assert [code for code, _ in _missing(entry)] == ["DOCUMENTS_ARE_NAMED_WHEN_IT_RUNS", "LOCAL_MODEL_NOT_USABLE"]


def test_the_answer_holds_no_secret_tenant_client_or_path(tmp_path: Path) -> None:
    settings = _sign_in(tmp_path).model_copy(update={
        "remote_config": write(tmp_path / "remote.json", remote_document(tmp_path)),
        "providers_setup_path": _connections(tmp_path, ("api", filled_json("api_provider", "api-contract.json"))
                                             ).providers_setup_path})
    environ = {ENTRA_VARIABLE: "entra-value-1", API_VARIABLE: "api-value-2"}
    text = json.dumps(integrations_view(settings, environ), default=str)
    hidden = (*environ.values(), VALUES["tenant"], "client-1", "subject-1", "A" * 64, str(tmp_path), tmp_path.name)
    assert [value for value in hidden if value in text] == []


def test_a_refused_configuration_is_shown_before_a_working_one(tmp_path: Path) -> None:
    settings = _connections(tmp_path, ("api", filled_json("api_provider", "api-contract.json")), ("bad", {}))
    assert overall(entries_of(settings, "gateway", {API_VARIABLE: "x"})) is State.INVALID


@pytest.mark.parametrize(("url", "code"), [
    ("http://127.0.0.1:8088", LOOPBACK), ("https://localhost", LOOPBACK), ("https://a.localhost/x", LOOPBACK),
    ("https://[::1]:1", LOOPBACK), ("https://[::ffff:127.0.0.1]", LOOPBACK), ("https://0.0.0.0", LOOPBACK),
    ("https://idp.example.com", RESERVED), ("https://idp.test.", RESERVED), ("https://EXAMPLE.org", RESERVED),
    ("https://points-here.corp", RESOLVED), ("", UNREADABLE), ("https://[broken", UNREADABLE),
    ("https://login.microsoftonline.com/x", None), ("https://10.0.0.8", None), ("https://not-there.corp", None)])
def test_what_counts_as_a_stand_in(url: str, code: str | None) -> None:
    def resolve(host: str) -> tuple[str, ...]:
        if host == "not-there.corp":
            raise OSError
        return ("127.0.0.1",) if host == "points-here.corp" else ("203.0.113.9",)

    assert stand_in(url, resolve=resolve) == code
