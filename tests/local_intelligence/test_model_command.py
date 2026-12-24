# SPDX-License-Identifier: AGPL-3.0-only
"""``pados model``: measured is not authorized, and only a person at a terminal authorizes."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from live_chain_support import LICENSE, persist, rehearsal_profile
from typer.testing import CliRunner

from pados.cli import model
from pados.compute_node.registry import NodeRegistry
from pados.compute_node.status import compute_nodes_status
from pados.config import Settings
from pados.identity import person
from pados.resources.models import profile_from_capability

CLI = CliRunner()
PROFILE = rehearsal_profile()
REF = PROFILE.artifact.model_ref
P1, P2, P3 = (f"00000000-0000-4000-8000-00000000000{n}" for n in (1, 2, 3))


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    settings = Settings(_env_file=None, PADOS_MODEL_CATALOG=str(tmp_path / "local" / "catalog.json"),
                        PADOS_COMPUTE_NODES_CONFIG=str(tmp_path / "local" / "nodes.json"))
    monkeypatch.setattr(model, "get_settings", lambda: settings)
    return tmp_path


def _report(home: Path, **changes: Any) -> Path:
    path = home / "report.json"
    path.write_text(json.dumps({
        "profile": PROFILE.model_dump(mode="json") | changes,
        "catalog_description": profile_from_capability(PROFILE, license=LICENSE).model_dump(mode="json")}), encoding="utf-8")
    return path


def _run(*arguments: str, **options: Any) -> Any:
    return CLI.invoke(model.model_app, list(arguments), **options)


def _register(home: Path) -> None:
    result = _run("register", str(_report(home)), "--profile-id", PROFILE.profile_id)
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("change", [{"context_length": 1_000_000}, {"vram_mb": 1}, {"tool_use": True, "structured_output": False},
                                    {"max_classification": "RESTRICTED"}, {"model_id": "ollama/other:1b@sha256:" + "0" * 64}])
def test_a_description_that_the_measurement_does_not_support_is_refused(home: Path, change: dict[str, Any]) -> None:
    path = _report(home)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["catalog_description"] | change != document["catalog_description"]
    path.write_text(json.dumps(document | {"catalog_description": document["catalog_description"] | change}), encoding="utf-8")
    refused = _run("register", str(path), "--profile-id", PROFILE.profile_id)
    assert refused.exit_code == 1 and "REFUSED PROFILE_REPORT_INVALID" in refused.output
    assert not (home / "local" / "catalog.json").exists()


def _person(monkeypatch: pytest.MonkeyPatch, typed: str) -> None:
    monkeypatch.setattr(person, "_at_terminal", lambda: True)
    monkeypatch.setattr(person, "_typed", lambda prompt: typed)
    monkeypatch.setattr(person, "_account", lambda: "someone")


def _projects() -> list[str]:
    listed: list[str] = json.loads(_run("list").stdout)["models"][0]["authorized_projects"]
    return listed


def test_registering_authorizes_nothing_and_can_be_repeated(home: Path) -> None:
    _register(home)
    _register(home)
    assert _projects() == []
    assert not (home / "local" / "nodes.json").exists()


@pytest.mark.parametrize("profile_id, changes, code", [
    ("mcp-" + "0" * 64, {}, "PROFILE_ID_UNEXPECTED"),
    (PROFILE.profile_id, {"profile_id": "mcp-" + "1" * 64}, "PROFILE_REPORT_INVALID"),
])
def test_a_report_that_is_not_the_expected_measurement_is_refused(home: Path, profile_id: str, changes: dict[str, Any],
                                                                  code: str) -> None:
    refused = _run("register", str(_report(home, **changes)), "--profile-id", profile_id)
    assert refused.exit_code == 1 and code in refused.output
    assert not (home / "local" / "catalog.json").exists()


def test_piped_input_cannot_authorize(home: Path) -> None:
    _register(home)
    refused = _run("authorize", REF, "--project", P1, input=PROFILE.profile_id[4:12] + "\n")
    assert refused.exit_code == 1 and "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in refused.output
    assert not (home / "local" / "nodes.json").exists()


@pytest.mark.parametrize("typed, project, ref, code", [
    ("yes", P1, REF, "CONFIRMATION_MISMATCH"),
    (PROFILE.profile_id[4:12], "*", REF, "PROJECT_ID_REQUIRED"),
    (PROFILE.profile_id[4:12], "my project", REF, "PROJECT_ID_REQUIRED"),
    (PROFILE.profile_id[4:12], P1, "ollama/other@sha256:" + "0" * 64, "MODEL_NOT_REGISTERED"),
])
def test_authorization_is_refused(home: Path, monkeypatch: pytest.MonkeyPatch, typed: str, project: str, ref: str,
                                  code: str) -> None:
    _register(home)
    _person(monkeypatch, typed)
    refused = _run("authorize", ref, "--project", project)
    assert refused.exit_code == 1 and code in refused.output
    assert not (home / "local" / "nodes.json").exists()


def test_a_person_authorizes_named_projects_and_revoking_ends_it(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _register(home)
    _person(monkeypatch, PROFILE.profile_id[4:12])
    assert _run("authorize", REF, "--project", P1).exit_code == 0
    second = _run("authorize", REF, "--project", P2)
    assert second.exit_code == 0 and f'"already_authorized": [\n    "{P1}"' in second.output  # shown before the question
    assert _projects() == [P1, P2]
    node, = NodeRegistry.load(home / "local" / "nodes.json").nodes
    assert node.allowed_models == (REF,) and node.max_classification.value == "INTERNAL"

    assert _run("revoke", REF).exit_code == 0
    assert _projects() == []
    node, = NodeRegistry.load(home / "local" / "nodes.json").nodes
    assert not node.authorized and node.allowed_models == ()
    # A revoked project does not return with the next authorization.
    assert _run("authorize", REF, "--project", P3).exit_code == 0
    assert _projects() == [P3]


def test_a_damaged_document_is_refused_and_kept(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _register(home)
    _person(monkeypatch, PROFILE.profile_id[4:12])
    nodes = home / "local" / "nodes.json"
    nodes.write_text("{", encoding="utf-8")
    assert _run("authorize", REF, "--project", P1).exit_code == 1
    assert nodes.read_text(encoding="utf-8") == "{"


def test_revoking_says_so_when_nothing_was_revoked(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    nowhere = _run("revoke", REF)
    assert nowhere.exit_code == 1 and "REGISTRATIONS_NOT_FOUND" in nowhere.output and "nodes.json" in nowhere.output
    _register(home)
    _person(monkeypatch, PROFILE.profile_id[4:12])
    assert _run("authorize", REF, "--project", P1).exit_code == 0
    typo = _run("revoke", REF[:-1])
    assert typo.exit_code == 1 and "MODEL_NOT_AUTHORIZED" in typo.output and '"revoked"' not in typo.output
    assert _projects() == [P1]


def test_a_tag_that_was_pulled_again_replaces_the_old_measurement(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old = rehearsal_profile(manifest_seed="f")
    assert old.artifact.artifact_ref == PROFILE.artifact.artifact_ref and old.artifact.model_ref != REF
    persist(home / "local" / "catalog.json", old)
    _register(home)
    assert [item["model_ref"] for item in json.loads(_run("list").stdout)["models"]] == [REF]


def test_the_node_check_does_not_probe_a_model_authorization(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _register(home)
    _person(monkeypatch, PROFILE.profile_id[4:12])
    assert _run("authorize", REF, "--project", P1).exit_code == 0
    status = compute_nodes_status(str(home / "local" / "nodes.json"), core_ready=True, http=lambda _: pytest.fail("probed"))
    assert status["status"] == "COMPUTE_NODES_NOT_CONFIGURED"


def test_an_earlier_authorization_is_reported_and_never_hidden(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _register(home)
    _person(monkeypatch, PROFILE.profile_id[4:12])
    assert _run("authorize", REF, "--project", P1).exit_code == 0
    again = _run("register", str(home / "report.json"), "--profile-id", PROFILE.profile_id)
    assert again.exit_code == 0 and json.loads(again.stdout)["authorized_projects"] == [P1]
    persist(home / "local" / "catalog.json", rehearsal_profile(manifest_seed="f"))  # the tag now holds another model
    listed = json.loads(_run("list").stdout)
    assert listed["models"][0]["authorized_projects"] == [] and listed["authorized_without_measurement"] == [REF]
