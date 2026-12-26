# SPDX-License-Identifier: AGPL-3.0-only
"""Machines and connectivity work without a setting in an installation: their commands use one place that an installation finds by itself."""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pados.cli.main import app
from pados.config import get_settings
from pados.connectivity.config import ConnectivityConfig
from pados.install import home as places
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


def test_a_checkout_uses_one_folder_wherever_a_command_starts(home: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_CONFIG_FILE", "")
    monkeypatch.delenv("PADOS_PROVIDERS_SETUP", raising=False)
    get_settings.cache_clear()
    found = set()
    for _ in range(2):
        monkeypatch.chdir(tmp_path_factory.mktemp("anywhere"))
        found.add((record_cleanup.deletions().path, places.own_folder("factory")))
    folder = places.checkout_root() / "runtime" / "local"
    assert found == {(folder / record_cleanup.deletions().path.name, folder / "factory")}


def test_the_root_of_a_checkout_is_its_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    assert places.checkout_root() == Path(__file__).resolve().parents[2]


def test_no_working_folder_of_a_checkout_is_in_an_installation(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.dev_factory.cli import _runs
    from pados.exclusive_inference.live import session_store
    from pados.operability.log_settings import log_policy
    from pados.operations.backup_sets import backup_root
    from pados.work_kinds.language_servers import language_servers
    from pados.work_kinds.project_checks import registered_checks
    from pados.work_management.factory_view import factory_root

    def used() -> list[Path]:
        settings = get_settings()
        root = factory_root()
        assert root is not None and root == _runs()
        return [root, session_store().directory, registered_checks(settings).area, language_servers(settings).area,
                log_policy(settings).directory, backup_root(settings)]

    assert used() == [home / name for name in ("factory", "exclusive-inference", "project-checks", "language-servers", "logs", "backups")]
    monkeypatch.setenv("PADOS_CONFIG_FILE", "")  # PADOS_HOME still names the installation
    get_settings.cache_clear()
    assert not any(path.is_relative_to(home) for path in used())


def test_every_place_that_asks_for_the_folder_of_an_installation_is_known() -> None:
    """A new one has to say why it may use the folder of an installation when PADOS runs from its source."""
    source = Path(places.__file__).resolve().parents[1]
    words = re.compile(r"resolve_home|default_home|LOCALAPPDATA|XDG_DATA_HOME|[\"']PADOS_HOME[\"']")
    assert {path.relative_to(source).as_posix() for path in source.rglob("*.py") if words.search(path.read_text(encoding="utf-8"))} == {
        "install/home.py",  # the rule itself
        "install/cli.py", "install/backup_cli.py", "install/envfile.py",  # commands whose object is an installation
        "install/carried_settings.py",  # the name of the setting only, which a carried folder may not bring
        "install/desktop.py", "install/data_work.py",  # the launcher of an installation, and its work on its own databases
        "identity/cli.py",  # reads the control token of an installation when the checkout has none; writes nothing
        "packs/document_intelligence/local_models.py",  # reads the owner's own models; writes nothing
        "execution/app_container.py", "execution/container_leftovers.py", "dev_factory/sandbox/windows.py",  # the folders of Windows for a container
        "dev_factory/pull_request.py", "product_loop/codex_provider.py", "capability_loop/mcp_stdio.py",
        "packs/language_servers/inside.py",  # names of variables for a child
    }
