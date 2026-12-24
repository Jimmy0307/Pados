# SPDX-License-Identifier: AGPL-3.0-only
"""Machines and connectivity work without a setting in an installation: their commands use one place that an installation finds by itself."""
from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pados.cli.main import app
from pados.config import get_settings
from pados.connectivity.config import ConnectivityConfig
from pados.install.home import owner_paths
from pados.operations import record_cleanup

RUN = CliRunner()
PUBLIC = "1.1.1.1:443"  # only written into a file here, never contacted


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("PADOS_HOME", str(tmp_path))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "config" / "pados.env"))
    monkeypatch.setenv("PADOS_MACHINES_CONFIG", "")
    monkeypatch.setenv("PADOS_CONNECTIVITY_CONFIG", "")
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def test_the_machine_list_says_what_to_do_instead_of_stopping(home: Path) -> None:
    done = RUN.invoke(app, ["machine", "list"])
    assert done.exit_code == 0 and "No machine is registered" in done.output and "pados machine add" in done.output
    assert json.loads(RUN.invoke(app, ["machine", "list", "--json"]).output) == []
    assert not (home / "data" / "local" / "machines.json").exists()  # reading makes no file
    missing = RUN.invoke(app, ["machine", "show", "nothing"])
    assert missing.exit_code == 1 and "MACHINE" in missing.output


def test_connectivity_is_written_once_and_found_at_the_next_start(home: Path) -> None:
    shown = json.loads(RUN.invoke(app, ["connectivity", "show"]).output)
    assert shown["status"] == "CONNECTIVITY_NOT_CONFIGURED" and "configure" in shown["to_configure"]
    assert "PADOS_CONNECTIVITY_CONFIG" not in owner_paths(home)
    done = RUN.invoke(app, ["connectivity", "configure", "--wan", PUBLIC, "--every", "900"])
    assert done.exit_code == 0, done.output
    path = home / "data" / "local" / "connectivity.json"
    found = ConnectivityConfig.load(str(path))
    assert found.wan_probe == ("1.1.1.1", 443) and found.background is not None and found.background.interval_seconds == 900
    assert owner_paths(home)["PADOS_CONNECTIVITY_CONFIG"] == str(path)
    again = RUN.invoke(app, ["connectivity", "configure", "--wan", PUBLIC])
    assert again.exit_code == 1 and "ALREADY_CONFIGURED" in again.output
    assert RUN.invoke(app, ["connectivity", "configure", "--wan", PUBLIC, "--replace"]).exit_code == 0
    assert json.loads(RUN.invoke(app, ["connectivity", "show"]).output)["status"] == "CONNECTIVITY_NOT_OBSERVED"


@pytest.mark.parametrize("address", ["example.org:443", "1.1.1.1", "127.0.0.1:80", "1.1.1.1:0"])
def test_an_address_that_can_not_be_tested_is_refused_before_it_is_written(home: Path, address: str) -> None:
    done = RUN.invoke(app, ["connectivity", "configure", "--wan", address])
    assert done.exit_code == 1 and "REFUSED CONNECTIVITY_CONFIG_INVALID" in done.output and "--wan" in done.output
    assert not (home / "data" / "local" / "connectivity.json").exists()


def test_a_checkout_writes_only_into_its_own_folder(home: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    own = tmp_path_factory.mktemp("checkout")
    monkeypatch.setenv("PADOS_CONFIG_FILE", "")
    monkeypatch.setenv("PADOS_PROVIDERS_SETUP", str(own / "runtime" / "local" / "providers.json"))
    get_settings.cache_clear()
    done = RUN.invoke(app, ["connectivity", "configure", "--wan", PUBLIC])
    assert done.exit_code == 0 and (own / "runtime" / "local" / "connectivity.json").is_file()
    assert record_cleanup.deletions().path.parent == own / "runtime" / "local"
    assert list(home.iterdir()) == []
