# SPDX-License-Identifier: AGPL-3.0-only
"""The data of the portable ZIP beside the program, and what follows when that folder is carried to another place."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pados.identity import fs_security, private_folders
from pados.install import data_place, desktop, home_marker, moved_home, postgres_cli
from pados.install.desktop import DesktopError, Program
from pados.install.envfile import read_config
from pados.install.home import config_file, ensure_layout
from pados.install.local_postgres import PostgresError
from tests.elevated import elevated
from tests.install.memory_keys import use_memory


@pytest.fixture
def renamed(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Path]]:
    """The databases are not there in these tests: which places they were told."""
    told: list[tuple[str, Path]] = []
    monkeypatch.setattr(moved_home, "_rename_in_databases", lambda home, before: told.append((before, home)))
    monkeypatch.setattr(moved_home, "bootstrap", lambda home: None)
    use_memory(monkeypatch)
    return told


def _program(folder: Path) -> Path:
    folder.mkdir(parents=True)
    (folder / "PADOS.exe").touch()
    return folder


def _used(home: Path, root: Path | None = None) -> Path:
    """Data as a first setup leaves it, with every place written for ``root``."""
    place = root or home
    home.mkdir(parents=True, exist_ok=True)
    home_marker.claim(home)
    ensure_layout(home)
    config_file(home).write_text(f"PADOS_DB_NAME=pados\nPADOS_PRODUCT_WORKSPACE_ROOT={place / 'data' / 'workspace'}\n"
                                 f"PADOS_PRODUCT_OBJECT_ROOT={place / 'data' / 'objects'}\nPADOS_BACKUP_ROOT={place.parent / 'mine'}\n",
                                 encoding="utf-8")
    return home


def _known(home: Path) -> Path:
    data_place.remember(home)
    return home


def test_only_a_portable_program_uses_the_folder_beside_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _program(tmp_path / "PADOS")
    monkeypatch.delenv("PADOS_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "usual"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "usual"))
    usual = desktop.resolve_home()
    assert Program(root).home() == usual
    (root / moved_home.FOLDER).touch()
    assert Program(root).home() == usual, "a file is no data folder"
    (root / moved_home.FOLDER).unlink()
    (root / moved_home.FOLDER).mkdir()
    assert Program(root).home() == root / moved_home.FOLDER
    with monkeypatch.context() as named:
        named.setenv("PADOS_HOME", str(tmp_path / "named"))
        assert Program(root).home() == tmp_path / "named", "a folder that a person named comes first, as everywhere else"
    (root / "install.txt").write_text(f"home={tmp_path / 'installed'}\n", encoding="utf-16")
    assert Program(root).home() == tmp_path / "installed"
    (root / "install.txt").write_text("home=\n", encoding="utf-16")
    assert Program(root).home() == usual, "an installed program never uses it"


def test_data_that_was_carried_names_its_new_place(tmp_path: Path, renamed: list[tuple[str, Path]]) -> None:
    before = _used(_program(tmp_path / "old") / moved_home.FOLDER)
    assert moved_home.follow(before) is False and renamed == []
    remote = {"staging_root": str(before / "data" / "remote"), "bind_host": "100.64.0.1", "project_workspaces": {"1": str(tmp_path / "own")}}
    (before / "config" / "remote.json").write_text(json.dumps(remote), encoding="utf-8")
    (tmp_path / "old").rename(tmp_path / "新 place")
    home = tmp_path / "新 place" / moved_home.FOLDER
    assert moved_home.follow(home) is True and renamed == [(str(before), home)]
    values = read_config(config_file(home))
    assert values["PADOS_PRODUCT_WORKSPACE_ROOT"] == str(home / "data" / "workspace")
    assert values["PADOS_PRODUCT_OBJECT_ROOT"] == str(home / "data" / "objects")
    assert values["PADOS_DB_NAME"] == "pados" and values["PADOS_BACKUP_ROOT"] == str(tmp_path / "old" / "mine"), "not below the data folder"
    said = json.loads((home / "config" / "remote.json").read_text(encoding="utf-8"))
    assert said == {**remote, "staging_root": str(home / "data" / "remote")}
    assert moved_home.follow(home) is False and len(renamed) == 1


@pytest.mark.parametrize("place", ["workspace", "restored-20261225010203", "restored-20261225010203/projects"])
def test_data_of_the_usual_folder_can_be_put_beside_the_program(tmp_path: Path, renamed: list[tuple[str, Path]], place: str) -> None:
    usual, home = tmp_path / "Local" / "PADOS", _program(tmp_path / "carried") / moved_home.FOLDER
    _used(home, usual)
    text = config_file(home).read_text(encoding="utf-8").replace(str(usual / "data" / "workspace"), str(usual / "data" / Path(place)))
    config_file(home).write_text(text, encoding="utf-8")
    assert moved_home.follow(home) is True and renamed == [(str(usual), home)]
    assert read_config(config_file(home))["PADOS_PRODUCT_WORKSPACE_ROOT"] == str(home / "data" / Path(place))


def test_a_move_that_was_interrupted_is_finished_by_the_next_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                   renamed: list[tuple[str, Path]]) -> None:
    before = _used(_program(tmp_path / "old") / moved_home.FOLDER)
    moved_home.follow(before)
    (tmp_path / "old").rename(tmp_path / "new")
    home = tmp_path / "new" / moved_home.FOLDER
    whole = moved_home.update_config
    monkeypatch.setattr(moved_home, "update_config", lambda *_: (_ for _ in ()).throw(OSError("ended here")))
    with pytest.raises(OSError, match="ended here"):
        moved_home.follow(home)
    monkeypatch.setattr(moved_home, "update_config", whole)
    assert moved_home.follow(home) is True and len(renamed) == 2
    assert str(tmp_path / "old") not in read_config(config_file(home))["PADOS_PRODUCT_WORKSPACE_ROOT"]


@pytest.mark.parametrize("then", ["old", "third"])
def test_a_move_that_was_interrupted_is_repaired_also_from_another_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, then: str,
                                                                         renamed: list[tuple[str, Path]]) -> None:
    """The databases name the second place already, the settings still the first one."""
    first = _used(_program(tmp_path / "old") / moved_home.FOLDER)
    moved_home.follow(first)
    (tmp_path / "old").rename(tmp_path / "new")
    second = tmp_path / "new" / moved_home.FOLDER
    with monkeypatch.context() as killed:
        killed.setattr(moved_home, "_rename_in_files", lambda *_: (_ for _ in ()).throw(OSError("ended here")))
        with pytest.raises(OSError, match="ended here"):
            moved_home.follow(second)
    renamed.clear()
    (tmp_path / "new").rename(tmp_path / then)
    home = tmp_path / then / moved_home.FOLDER
    assert moved_home.follow(home) is True
    assert (str(second), home) in renamed and (then == "old" or (str(first), home) in renamed)
    assert read_config(config_file(home))["PADOS_PRODUCT_WORKSPACE_ROOT"] == str(home / "data" / "workspace")
    marker = home_marker.read(home) or {}
    assert marker["place"] == str(home) and "moving" not in marker and str(second) in marker["earlier"]
    assert moved_home.follow(home) is False


def test_an_installation_is_never_changed(tmp_path: Path, renamed: list[tuple[str, Path]]) -> None:
    home = _used(tmp_path / "elsewhere", tmp_path / "before")
    text = config_file(home).read_text(encoding="utf-8")
    assert moved_home.follow(home) is False and renamed == []
    assert config_file(home).read_text(encoding="utf-8") == text and "place" not in (home_marker.read(home) or {})


@pytest.mark.skipif(sys.platform != "win32", reason="the folder of the ZIP for Windows")
def test_a_network_folder_and_a_disk_without_rights_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                renamed: list[tuple[str, Path]]) -> None:
    root = _program(tmp_path / "PADOS")
    home = root / moved_home.FOLDER
    home.mkdir()
    data_place.make_ready(home)
    with monkeypatch.context() as disk:
        disk.setattr(data_place, "_disk_keeps_rights", lambda _: False)
        with pytest.raises(PostgresError, match="DATA_DISK_WITHOUT_RIGHTS"):
            postgres_cli.run("start", home)
    real = os.path.realpath
    monkeypatch.setattr(data_place.os.path, "realpath", lambda path: r"\\server\share\PADOS-Data" if Path(path) == home else real(path))
    with pytest.raises(DesktopError, match="DATA_ON_NETWORK_FOLDER"):
        desktop.bring_up(Program(root), home, lambda _: None, lambda _: False)
    assert list(home.iterdir()) == [], "nothing was made there"


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="access lists and drive letters of Windows")


def _icacls(folder: Path, *words: str) -> None:
    subprocess.run(["icacls", str(folder), *words], check=True, capture_output=True)


@windows_only
def test_a_copy_that_every_account_can_read_becomes_private(tmp_path: Path, renamed: list[tuple[str, Path]]) -> None:
    before = _used(_program(tmp_path / "old") / moved_home.FOLDER)
    fs_security.make_private_directory(before / "data" / "identity")
    stick = tmp_path / "stick"
    stick.mkdir()
    _icacls(stick, "/grant", "*S-1-5-11:(OI)(CI)M")
    shutil.copytree(before.parent, stick / "PADOS")
    home = _known(stick / "PADOS" / moved_home.FOLDER)
    assert fs_security.windows_problem(home / "data" / "identity"), "the store of the sessions would be refused"
    data_place.make_ready(home)
    assert [fs_security.windows_problem(path) for path in (home, home / "data" / "identity", config_file(home))] == [None] * 3


@windows_only
def test_data_of_another_account_is_named_and_not_touched(tmp_path: Path, renamed: list[tuple[str, Path]]) -> None:
    home = _known(_used(_program(tmp_path / "PADOS") / moved_home.FOLDER))
    closed = home / "data" / "postgres"
    closed.mkdir(parents=True, exist_ok=True)
    _icacls(closed, "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F")
    try:
        if elevated():  # an administrator can look into it, so it is not closed; its list is still not touched
            as_it_was = private_folders.access_list(closed)
            data_place.make_ready(home)
            assert private_folders.access_list(closed) == as_it_was
            return
        with pytest.raises(PostgresError, match="DATA_OF_ANOTHER_ACCOUNT"):
            postgres_cli.run("start", home)
        assert fs_security.windows_problem(closed) is None, "its list is as it was"
        with pytest.raises(PermissionError):
            list(closed.iterdir())
    finally:
        private_folders.take_for_account(closed)
        _icacls(closed, "/reset")


@windows_only
def test_a_folder_that_cannot_be_written_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, renamed: list[tuple[str, Path]]) -> None:
    home = _known(_used(_program(tmp_path / "PADOS") / moved_home.FOLDER))

    def refused(**_: object) -> None:
        raise OSError(19, "The media is write protected")

    monkeypatch.setattr(data_place.tempfile, "TemporaryFile", refused)
    with pytest.raises(PostgresError, match="DATA_FOLDER_NOT_WRITABLE"):
        data_place.make_ready(home)


@windows_only
def test_another_drive_letter_is_another_place(tmp_path: Path, renamed: list[tuple[str, Path]]) -> None:
    _program(tmp_path / "disk" / "PADOS")
    one, two = [f"{item}:" for item in "QXYZWVU" if not Path(f"{item}:/").exists()][:2]
    subprocess.run(["subst", one, str(tmp_path / "disk")], check=True)
    try:
        home = _used(Path(f"{one}/PADOS") / moved_home.FOLDER)
        assert moved_home.follow(home) is False
    finally:
        subprocess.run(["subst", one, "/D"], check=True)
    subprocess.run(["subst", two, str(tmp_path / "disk")], check=True)
    try:
        now = _known(Path(f"{two}/PADOS") / moved_home.FOLDER)
        data_place.make_ready(now)
        assert moved_home.follow(now) is True and renamed == [(str(home), now)]
        assert read_config(config_file(now))["PADOS_PRODUCT_WORKSPACE_ROOT"] == str(now / "data" / "workspace")
    finally:
        subprocess.run(["subst", two, "/D"], check=True)
