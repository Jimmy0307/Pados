# SPDX-License-Identifier: AGPL-3.0-only
"""Spending limits, the exclusive mode page and the cloud provider template over the real app (no database)."""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from pados.compute_node.gateway_contract import load_gateway_contract
from pados.runtime_plane.process_start import process_start
from pados.exclusive_inference import control, view
from pados.exclusive_inference.config import CONFIG_SCHEMA
from pados.exclusive_inference.inventory import ProcessFact
from pados.exclusive_inference.live import config_file, session_store
from pados.identity.scopes import SESSION_ALLOWED, SESSION_DENIED
from pados.runtime_plane.plan import gateway_model_ref
from pados.runtime_plane.spending import LIMIT_REACHED, Limit, SpendingLedger, SpendingRefused
from tests.runtime_plane.test_runtime_plane_routes import World, world

__all__ = ["world"]
API = {"provider_id": "acme", "display_name": "Acme", "base_url": "https://api.example.com/v1", "auth_env": "ACME_API_KEY",
       "context_tokens": 32_000}
TEMPLATE = "/control/provider-templates/openai-compatible"


def make(world: World, **change: Any) -> Any:
    return world.client.post(TEMPLATE, json={"expected_revision": world.store.load().revision, **API, **change})


def test_the_template_writes_a_valid_contract_and_a_provider_that_is_off(world: World) -> None:
    made = make(world, output_field="max_completion_tokens", send_temperature=False)
    assert made.status_code == 200, made.text
    shown = made.json()["provider"]
    assert shown["enabled"] is False and shown["gateway"]["auth_env"] == "ACME_API_KEY"
    item = world.store.load().get("acme")
    assert item is not None and item.contract_path is not None and item.max_classification.value == "PUBLIC"
    contract = load_gateway_contract(item.contract_path)
    assert contract.auth.auth_ref == "secretref://env/ACME_API_KEY" and contract.base_url == "https://api.example.com/v1"
    assert contract.public_only is True
    assert contract.chat.request_template == {"model": "{{model}}", "messages": "{{messages}}",
                                              "max_completion_tokens": "{{max_output_tokens}}"}
    assert make(world).json()["detail"] == "PROVIDER_ID_IN_USE"


def _as_before_the_rule(world: World, **edits: Any) -> tuple[bool, str]:
    """The file as the form wrote it at first, or changed by hand; and whether the page asks to add it again."""
    item = world.store.load().get("acme")
    assert item is not None and item.contract_path is not None
    path = Path(item.contract_path)
    document = {key: value for key, value in json.loads(path.read_text(encoding="utf-8")).items() if key != "public_only"}
    path.write_text(json.dumps({**document, **edits}), encoding="utf-8")
    contract, before = load_gateway_contract(str(path)), path.read_bytes()
    [shown] = [row for row in world.client.get("/control/providers").json()["providers"] if row["provider_id"] == "acme"]
    assert path.read_bytes() == before and contract.public_only is False
    return shown["gateway"]["add_again"], gateway_model_ref("acme", "m", contract)


@pytest.mark.parametrize("form", [{}, {"output_field": "max_completion_tokens", "send_temperature": False,
                                       "max_classification": "INTERNAL", "timeout_seconds": 90}])
def test_a_connection_of_the_form_from_before_the_address_rule_is_named_on_the_page(world: World, form: dict[str, Any]) -> None:
    assert make(world, **form).json()["provider"]["gateway"]["add_again"] is False
    asked, ref = _as_before_the_rule(world)
    assert asked is True
    assert _as_before_the_rule(world)[1] == ref  # the authorization still names the same content
    assert _as_before_the_rule(world, circuit={"failure_threshold": 9, "open_seconds": 5})[0] is False  # written by a person


@pytest.mark.parametrize(("change", "code"), [
    ({"auth_env": "sk-" + "a1B2" * 12}, "PROVIDER_AUTH_ENV_NAME_INVALID"),
    ({"base_url": "http://api.example.com/v1"}, "PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS"),
    ({"base_url": "https://127.0.0.1/v1"}, "PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS"),
    ({"base_url": "https://192.168.1.10/v1"}, "PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS"),
    ({"base_url": "https://169.254.169.254/v1"}, "PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS"),
    ({"base_url": "https://[::ffff:10.0.0.5]/v1"}, "PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS"),
    ({"base_url": "https://user:pw@api.example.com/v1"}, "PROVIDER_CLOUD_URL_MUST_BE_PUBLIC_HTTPS"),
    ({"max_classification": "CONFIDENTIAL"}, "PROVIDER_CLOUD_CLASSIFICATION_TOO_HIGH"),
    ({"auth_env": "PADOS_CONTROL_API_TOKEN_HASH"}, "GATEWAY_AUTH_REFERENCE_RESERVED"),
    ({"provider_id": "../x"}, "PROVIDER_SETTINGS_INVALID"),
    ({"provider_id": "exclusive-session"}, "PROVIDER_ID_RESERVED"),
])
def test_the_template_refuses_and_repeats_no_key(world: World, change: dict[str, Any], code: str) -> None:
    refused = make(world, **change)
    assert refused.status_code == 422 and refused.json()["detail"] == code
    assert "sk-" not in refused.text and world.store.load().providers == ()
    assert not list(world.folder.rglob("gateway-contracts/*.json"))


def test_limits_are_read_and_only_for_gateways(world: World) -> None:
    empty = world.client.get("/control/spending-limits").json()
    assert empty["spending"] == [] and empty["providers"] == []
    make(world)
    ledger = SpendingLedger(Path(world.settings.providers_setup_path).parent / "spending.json")
    ledger.set_limit("acme", Limit("USD", Decimal("2")))
    ledger.hold("acme", "USD", Decimal("1.5"))
    (row,) = world.client.get("/control/spending-limits").json()["spending"]
    assert (row["limit"], row["held"], row["left"]) == ("2", "1.5", "0.5")
    with pytest.raises(SpendingRefused, match=LIMIT_REACHED):
        ledger.hold("acme", "USD", Decimal("0.6"))
    for body in ({"provider_id": "ollama-local"}, {"provider_id": "nobody"}):
        refused = world.client.put("/control/spending-limits", json={**body, "currency": "USD", "amount": "1"})
        assert refused.json()["detail"] == "SPENDING_LIMIT_ONLY_FOR_GATEWAYS"
    for amount in ("-1", "NaN", "x"):
        body = {"provider_id": "acme", "currency": "USD", "amount": amount}
        assert world.client.put("/control/spending-limits", json=body).status_code == 422


def test_an_unreadable_ledger_is_an_error_and_not_an_empty_list(world: World) -> None:
    make(world)
    (Path(world.settings.providers_setup_path).parent / "spending.json").write_text("{", encoding="utf-8")
    broken = world.client.get("/control/spending-limits")
    assert broken.status_code == 503 and broken.json()["detail"] == "SPENDING_STORE_UNREADABLE"


def _configure(folder: Path, **change: Any) -> None:
    model = folder / "tiny.gguf"
    model.write_bytes(b"GGUF" + b"\0" * 64)
    path = config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": CONFIG_SCHEMA, "runtime": {"executable": sys.executable, "model": str(model)},
                                **change}), encoding="utf-8")


def test_the_check_shows_numbers_and_the_command_but_no_private_program(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = world.client.get("/control/exclusive-inference/preflight").json()
    assert missing["check"] is None and missing["code"] and missing["config_file"].endswith("config.json")
    program = str(world.folder / "player.exe")
    facts = (ProcessFact(1, 1.0, "player.exe", program, 700, False, False, None),
             ProcessFact(2, 1.0, "secret-diary.exe", str(world.folder / "secret-diary.exe"), 900, False, False, None))
    monkeypatch.setattr("pados.exclusive_inference.inventory.processes", lambda: facts)
    _configure(world.folder, suspend=[program])
    view_now = view.Preflight().view()
    check = view_now["check"]
    assert [item["name"] for item in check["will_pause"]] == ["player.exe"]
    assert "secret-diary" not in json.dumps(view_now) and str(world.folder) not in json.dumps(view_now["configuration"])
    assert check["resources"]["ram_total_mib"] > 0
    if check["ready"]:
        assert check["command"] == f"pados exclusive run --approve {check['plan_id']}"
    else:
        assert check["command"] is None and check["refusals"]


def test_the_session_states(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def shown() -> dict[str, Any]:
        return dict(world.client.get("/control/exclusive-inference").json())

    assert shown()["state"] == "IDLE" and shown()["session"] is None
    store = session_store()
    store.directory.mkdir(parents=True, exist_ok=True)
    served = control.Served("http://127.0.0.1:18080", "tiny.gguf", str(world.folder / "tiny.gguf"), 8192)
    created = process_start(control.psutil.Process(os.getpid()))
    me = control.SessionState(session_id="s1", owner_pid=os.getpid(), owner_created=created, started_at="2026-12-24T00:00:00Z",
                              paused=(), server_pid=os.getpid(), server_created=created, served=served)
    store.save(me)
    running = shown()
    assert running["state"] == "RUNNING" and running["session"]["model"] == "tiny.gguf"
    assert str(world.folder) not in json.dumps(running)
    store.save(control.replace(me, owner_pid=999_999_999))
    assert shown()["state"] == "NEEDS_RESTORE" and shown()["commands"]["restore"] == "pados exclusive restore"
    store.path.write_text("{", encoding="utf-8")
    assert shown()["state"] == "UNREADABLE"


def test_no_route_starts_exclusive_mode_and_money_needs_the_control_token(world: World) -> None:
    routes = {(method, route.path) for route in world.client.app.routes  # type: ignore[attr-defined]
              for method in getattr(route, "methods", None) or () if "exclusive" in getattr(route, "path", "")}
    assert {method for method, _ in routes} <= {"GET", "HEAD"} and routes
    for key in [("PUT", "/control/spending-limits"), ("DELETE", "/control/spending-limits"), ("POST", TEMPLATE)]:
        assert key in SESSION_DENIED and key not in SESSION_ALLOWED
