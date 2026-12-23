# SPDX-License-Identifier: AGPL-3.0-only
"""Labels rest on evidence that exists, and every template is accepted by the product's own loader."""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest

from pados.compute_node.gateway_contract import parse_gateway_contract
from pados.external_integrations.catalog import INTEGRATIONS, RUNBOOK
from pados.external_integrations.checks import speaks_openai
from pados.external_integrations.model import Label
from pados.identity.actors import load_actor_directory
from pados.identity.oidc.config import load_oidc_config
from pados.remote.config import RemoteConfig
from tests.external_integrations.integrations_support import (
    BY_ID,
    ROOT,
    filled,
    filled_json,
    remote_document,
    script,
    write,
)


def test_the_seven_and_their_labels() -> None:
    assert {item.integration_id: item.label for item in INTEGRATIONS} == {
        "entra": Label.SIMULATED_PASS, "google": Label.SIMULATED_PASS, "gateway": Label.SIMULATED_PASS,
        "webauthn": Label.SIMULATED_PASS, "clamav": Label.ADAPTER_READY, "corpus": Label.SIMULATED_PASS,
        "api_provider": Label.SIMULATED_PASS}
    assert not any("LIVE_PASS" in label.value for label in Label)  # no label claims a real service


@pytest.mark.parametrize("item", INTEGRATIONS, ids=lambda item: item.integration_id)
def test_every_piece_of_evidence_and_runbook_exists(item: object) -> None:
    found = BY_ID[item.integration_id]  # type: ignore[attr-defined]
    assert found.evidence and (ROOT / found.runbook).is_file() and (ROOT / RUNBOOK).is_file()
    for piece in found.evidence:
        name, _, test = piece.partition("::")
        assert (ROOT / name).is_file(), piece
        assert not test or f"def {test}(" in (ROOT / name).read_text(encoding="utf-8"), piece


@pytest.mark.parametrize("item", INTEGRATIONS, ids=lambda item: item.integration_id)
def test_the_shown_command_is_one_the_script_understands(item: object) -> None:
    words = shlex.split(BY_ID[item.integration_id].acceptance)  # type: ignore[attr-defined]
    assert words[:2] == ["python", "scripts/acceptance/external_acceptance.py"]
    assert script()._parser().parse_args(words[2:]).command == words[2]


def test_fields_are_used_valid_and_never_for_a_secret() -> None:
    for item in INTEGRATIONS:
        text = "".join(template.text for template in item.templates)
        for field in item.fields:
            assert f"<{field.name}>" in text, (item.integration_id, field.name)
            assert re.fullmatch(field.pattern, field.example), field.name
            assert not field.value or re.fullmatch(field.pattern, field.value), field.name
            assert not re.search(r"secret|key|token|password|credential", field.name)
        unknown = set(re.findall(r"<([a-z_]+)>", text)) - {field.name for field in item.fields}
        assert not unknown, (item.integration_id, unknown)


@pytest.mark.parametrize("kind", ["entra", "google"])
def test_the_sign_in_templates_load(tmp_path: Path, kind: str) -> None:
    config = load_oidc_config(write(tmp_path / "oidc.json", filled_json(kind, "oidc.json")), "http://127.0.0.1:8088")
    assert config is not None and [provider.kind for provider in config.providers] == [kind]
    actors = load_actor_directory(write(tmp_path / "actors.json", filled_json(kind, "actors.json")))
    assert len(actors) == 1
    # the actor's issuer is the one the provider names, or nobody could ever sign in
    issuer = filled_json(kind, "actors.json")["actors"][0]["issuer"]
    assert issuer == config.providers[0].discovery_issuer


def test_the_connection_templates_load_and_start_closed() -> None:
    gateway = parse_gateway_contract(filled_json("gateway", "gateway-contract.json"))
    api = parse_gateway_contract(filled_json("api_provider", "api-contract.json"))
    assert speaks_openai(api) and not gateway.policy.execution_enabled and not api.policy.execution_enabled
    assert api.policy.max_classification.value == "PUBLIC"


def test_the_remote_template_loads_once_the_marked_values_are_there(tmp_path: Path) -> None:
    config = RemoteConfig.from_mapping(remote_document(tmp_path))
    assert config.presence_rp_id == "pados.example.com" and len(config.registry.actors()) == 1
    with pytest.raises(ValueError, match="REMOTE_"):  # the marks themselves are refused, so they cannot be forgotten
        RemoteConfig.from_mapping(filled_json("webauthn", "remote.json"))


def test_the_other_templates() -> None:
    assert "clamav:/usr/bin/clamdscan" in filled(BY_ID["clamav"], "settings")
    assert json.loads(filled(BY_ID["clamav"], "remote.json-part")) == {"malware_scanner": "clamav:/usr/bin/clamdscan"}
    assert set(filled_json("corpus", "questions.json")) == {"questions", "unanswerable"}


def test_the_page_has_words_for_every_missing_code_in_both_languages() -> None:
    source = (ROOT / "src/pados/external_integrations/checks.py").read_text(encoding="utf-8")
    codes = set(re.findall(r'Missing\("([A-Z_]+)"', source)) | {"SETTING_NOT_SET", "ENVIRONMENT_VARIABLE_NOT_SET"}
    words = (ROOT / "web/src/i18n/integrations.ts").read_text(encoding="utf-8")
    assert len(codes) == 11 and [code for code in codes if words.count(f'"integrations.missing.{code}"') != 2] == []


def test_the_runbook_states_the_labels_of_the_catalogue() -> None:
    rows = [line for line in (ROOT / RUNBOOK).read_text(encoding="utf-8").splitlines() if "`NOT_LIVE_VALIDATED` |" in line]
    order = ("entra", "google", "gateway", "webauthn", "clamav", "corpus", "api_provider")
    assert [re.findall(r"`([A-Z_]+)`", row)[0] for row in rows] == [BY_ID[name].label.value for name in order]
