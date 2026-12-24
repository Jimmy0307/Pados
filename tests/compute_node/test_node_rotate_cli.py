"""``pados node rotate`` and ``approval-line`` as a person runs them, and what ``code``, ``revoke`` and ``remove`` say."""
import json
from pathlib import Path

import pytest
from device_support import PROJECT_A, home_settings, serving, set_up
from typer.testing import CliRunner

from pados.cli import node as command
from pados.compute_node.approval_notice import approved_devices
from pados.compute_node.enrolment import add_device, authorize_device, available_models
from pados.compute_node.node_setup import decode_join_code
from pados.config import Settings

CLI = CliRunner()


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    made = home_settings(tmp_path)
    monkeypatch.setattr(command, "get_settings", lambda: made)
    return made


def test_a_new_code_is_written_to_a_private_file_and_differs(tmp_path: Path, settings: Settings) -> None:
    _config, before = set_up(command._directory(settings))
    done = CLI.invoke(command.node_app, ["rotate", "--code-file", str(tmp_path / "code")])
    assert done.exit_code == 0, done.output
    after = decode_join_code((tmp_path / "code").read_text(encoding="utf-8"))
    assert after.node_id == before.node_id
    assert after.credential != before.credential and after.fingerprint != before.fingerprint
    assert after.credential not in done.output and before.credential not in done.output
    assert "REFUSED_NOW" in done.output and "pados node add" in done.output


def test_rotating_a_computer_that_is_no_device_is_refused(settings: Settings) -> None:
    done = CLI.invoke(command.node_app, ["rotate"])
    assert done.exit_code == 1 and "DEVICE_NOT_SET_UP" in done.output


def test_the_approval_line_and_the_hint_after_revoke(tmp_path: Path, settings: Settings) -> None:
    line = ["approval-line", "--project", PROJECT_A]
    assert "NO_DEVICE_ALLOWED_FOR_PROJECT" in CLI.invoke(command.node_app, line).output
    config, code = set_up(tmp_path / "device")
    with serving(config, code):
        node, evidence = add_device(settings, code)
    authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=available_models(evidence), evidence=evidence)
    shown = CLI.invoke(command.node_app, line)
    assert shown.exit_code == 0, shown.output
    names = approved_devices("Write the brief.\n" + shown.stdout.rstrip("\r\n")).names
    assert names == {f"{node.node_id} certificate sha256 {code.fingerprint}"}
    for verb in ("revoke", "remove"):
        done = CLI.invoke(command.node_app, [verb, node.node_id])
        assert done.exit_code == 0 and "pados node rotate" in json.loads(done.stdout)["note"]


def test_the_help_of_code_says_that_it_is_the_same_code() -> None:
    assert "same code" in " ".join(CLI.invoke(command.node_app, ["code", "--help"]).output.split())
