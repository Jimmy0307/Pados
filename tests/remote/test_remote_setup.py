# SPDX-License-Identifier: AGPL-3.0-only
"""``pados remote setup`` and ``confirm``: no JSON by hand, and still no way for a browser session to enrol itself."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pados.remote import cli, setup
from pados.remote.config import RemoteConfig
from pados.remote.enrolment import MAX_PENDING, EnrolmentError, PendingEnrolments, check_code
from pados.remote.setup import Project
from tests.remote.presence_support import SoftwareAuthenticator
from tests.remote.remote_slice_support import build_slice

ONE = Project("11111111-1111-1111-1111-111111111111", "One", "C:/work/one")
TWO = Project("22222222-2222-2222-2222-222222222222", "Two", "")


@pytest.fixture
def written(tmp_path: Path) -> tuple[Path, str]:
    document, code = setup.with_owner(setup.new_document(tmp_path, 8088), [ONE], new_code=False)
    Path(document["ledger_path"]).parent.mkdir(parents=True)
    path = tmp_path / "remote.json"
    setup.write_document(path, document)
    assert code
    return path, code


def test_setup_makes_a_configuration_that_the_server_accepts(written: tuple[Path, str]) -> None:
    path, code = written
    config = RemoteConfig.load(str(path))
    session = config.registry.authenticate("owner", code)
    assert session.actor.may_approve and session.actor.projects == {ONE.project_id}
    assert session.actor.presence_credentials == () and config.presence_rp_id == "localhost"
    assert config.bind_host == "127.0.0.1" and config.workspace_for(ONE.project_id) == Path(ONE.folder)
    assert code not in path.read_text(encoding="utf-8")


def test_a_second_setup_keeps_the_code_and_the_devices(written: tuple[Path, str]) -> None:
    path, code = written
    row = SoftwareAuthenticator().descriptor()
    shown = setup.pending_of(setup.read_document(path)).add("owner", row)["check_code"]
    setup.confirm(path, shown)
    again, new = setup.with_owner(setup.read_document(path), [ONE, TWO], new_code=False)
    assert new is None and again["actors"][0]["presence_credentials"] == [row]
    assert again["actors"][0]["projects"] == [ONE.project_id, TWO.project_id]
    changed, new = setup.with_owner(again, [ONE], new_code=True)
    setup.write_document(path, changed)
    with pytest.raises(PermissionError):
        RemoteConfig.load(str(path)).registry.authenticate("owner", code)
    assert new and RemoteConfig.load(str(path)).registry.authenticate("owner", new)


def test_only_the_code_of_this_very_device_enrols_it(written: tuple[Path, str]) -> None:
    path, _ = written
    before = path.read_bytes()
    device, foreign = SoftwareAuthenticator().descriptor(), SoftwareAuthenticator().descriptor()
    shown = setup.pending_of(setup.read_document(path)).add("owner", device)["check_code"]
    for wrong, code in ((check_code("owner", foreign), "CHECK_CODE_NOT_FOUND"), ("", "CHECK_CODE_INVALID"),
                        (check_code("viewer", device), "CHECK_CODE_NOT_FOUND"), ("yes", "CHECK_CODE_INVALID")):
        with pytest.raises(EnrolmentError, match=code):
            setup.confirm(path, wrong)
    assert path.read_bytes() == before
    assert setup.confirm(path, shown.lower().replace("-", " ")) == {"actor_id": "owner", "label": device["label"], "devices": 1}
    with pytest.raises(EnrolmentError, match="CHECK_CODE_NOT_FOUND"):
        setup.confirm(path, shown)  # once
    assert setup.remove_devices(path) == 1 and setup.read_document(path)["actors"][0]["presence_credentials"] == []


def test_a_waiting_device_expires_and_the_list_is_bounded(tmp_path: Path) -> None:
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    pending = PendingEnrolments(tmp_path / "p.json", clock=lambda: now[0])
    codes = [pending.add(f"actor-{index}", SoftwareAuthenticator().descriptor())["check_code"] for index in range(MAX_PENDING)]
    with pytest.raises(EnrolmentError, match="TOO_MANY"):
        pending.add("one-more", SoftwareAuthenticator().descriptor())
    pending.add("actor-0", SoftwareAuthenticator().descriptor())  # a new request takes the place of the old
    with pytest.raises(EnrolmentError, match="NOT_FOUND"):
        pending.take(codes[0])
    now[0] += timedelta(minutes=10)
    assert pending.waiting() == []
    with pytest.raises(EnrolmentError, match="NOT_FOUND"):
        pending.take(codes[1])


def test_the_server_remembers_a_device_and_enrols_nothing(tmp_path: Path) -> None:
    pending = PendingEnrolments(tmp_path / "ledger" / "pending.json")
    item = build_slice(tmp_path, pending=pending)
    device = SoftwareAuthenticator()
    options = item.client.post("/remote/v1/presence/enrollment-options", headers=item.viewer_headers).json()["public_key"]
    answer = item.client.post("/remote/v1/presence/enrollment-descriptor", headers=item.viewer_headers, json={
        "challenge": options["challenge"], "registration": device.registration(options), "label": "phone"})
    assert answer.status_code == 200, answer.text
    (row,) = pending.waiting()
    assert row["actor_id"] == "viewer" and answer.json()["check_code"] == check_code("viewer", row["descriptor"])
    viewer = item.service.registry.get("viewer")
    assert viewer is not None and viewer.presence_credentials == ()


def test_the_commands_need_a_terminal(written: tuple[Path, str], monkeypatch: pytest.MonkeyPatch) -> None:
    for command in ("setup", "confirm", "remove-devices"):
        done = CliRunner().invoke(cli.remote_app, [command], input="y\n")
        assert done.exit_code == 1 and "TERMINAL_REQUIRED" in done.output


def test_setup_and_confirm_as_a_person_runs_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.config import get_settings

    config = tmp_path / "config"
    config.mkdir()
    (config / "pados.env").write_text("# mine\nPADOS_ENV=local\n", encoding="utf-8")
    monkeypatch.setenv("PADOS_HOME", str(tmp_path))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(config / "pados.env"))
    monkeypatch.setattr(cli, "_terminal", lambda: None)
    monkeypatch.setattr(setup, "projects_of", lambda settings: (ONE, TWO))
    get_settings.cache_clear()
    done = CliRunner().invoke(cli.remote_app, ["setup"], input="y\n")
    assert done.exit_code == 0, done.output
    path = config / "remote.json"
    assert (config / "pados.env").read_text(encoding="utf-8") == f"# mine\nPADOS_ENV=local\nPADOS_REMOTE_CONFIG={path}\n"
    monkeypatch.setenv("PADOS_REMOTE_CONFIG", str(path))
    get_settings.cache_clear()
    shown = setup.pending_of(setup.read_document(path)).add("owner", SoftwareAuthenticator().descriptor())["check_code"]
    done = CliRunner().invoke(cli.remote_app, ["confirm"], input=f"{shown}\n")
    assert done.exit_code == 0 and shown not in done.output.split("shows")[0], done.output
    assert len(json.loads(path.read_text(encoding="utf-8"))["actors"][0]["presence_credentials"]) == 1
    get_settings.cache_clear()
