# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811  (pytest takes the imported fixtures by their names)
"""Names and rights that Windows allows and few programs expect. Whatever stops a take-over has to be found before its first change."""
from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from pados.identity import long_paths, private_folders
from pados.install import carried_data, desktop_data, home_marker, moved_home
from pados.install.data_place import is_link
from pados.install.desktop import DesktopError
from pados.install.envfile import read_config
from pados.install.home import config_file
from tests.elevated import elevated
from tests.install.test_carried_allow_list import _aside
from tests.install.test_carried_data import Asked, Portable, _icacls, _open, _state, _write, asked, carried, pytestmark  # noqa: F401
from tests.install.test_carried_links import _link, _look, outside  # noqa: F401

DEVICES = ("nul", "con", "aux.c", "NUL.txt", "com1")
PROJECTS = ("data/workspace/shop", "data/restored-20260101000000/projects/shop")


def _raw(path: Path) -> str:
    return f"\\\\?\\{path}"  # written here once more, so that the product does not check itself


def _odd(folder: Path, name: str) -> Path:
    """A file as Git Bash leaves it after "> nul"."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(_raw(folder / name), "wb") as file:
        file.write(b"mine")
    return folder / name


def _read(path: Path) -> bytes:
    with open(_raw(path), "rb") as file:
        return file.read()


def _rights(path: Path) -> str:
    return private_folders.access_list(Path(_raw(path)))


@pytest.mark.parametrize("project", PROJECTS)
def test_names_of_devices_are_ordinary_names(carried: tuple[Portable, Path], outside: Path, tmp_path: Path, project: str) -> None:
    program, home = carried
    files = [_odd(home / project, name) for name in DEVICES] + [_odd(home / project / "deep", "nul")]
    subprocess.run(["icacls", _raw(files[0]), "/grant", "*S-1-1-0:F"], check=True, capture_output=True)
    _icacls(home, "/grant", "*S-1-1-0:(OI)(CI)R")
    os.rename(_link(home / project / "packages" / "short", outside), _raw(home / project / "packages" / "nul"))
    assert all(";;;WD)" in _rights(path) for path in files)
    before = _look(outside)
    assert _open(program)["status"] == "RUNNING"
    assert all(_read(path) == b"mine" and ";;;WD)" not in _rights(path) for path in files) and _look(outside) == before
    assert not os.path.lexists(_raw(home / project / "packages" / "nul"))
    assert os.path.isjunction(_raw(_aside(home) / project / "packages" / "nul"))
    there = Portable(program.root.rename(tmp_path / "c"))
    moved = there.root / moved_home.FOLDER
    _open(there)
    assert all(_read(moved / path.relative_to(home)) == b"mine" for path in files)
    assert desktop_data.delete(moved) == [] and not moved.exists() and _look(outside) == before


def test_what_goes_aside_can_have_the_name_of_a_device(carried: tuple[Portable, Path], outside: Path) -> None:
    program, home = carried
    _odd(home, "nul")
    _odd(home / "cache", "con")
    _open(program)
    assert _read(_aside(home) / "nul") == b"mine" and _read(_aside(home) / "cache" / "con") == b"mine"


def test_delete_data_deletes_a_name_with_a_dot_at_its_end(carried: tuple[Portable, Path]) -> None:
    program, home = carried
    _open(program)
    _odd(home / "data" / "workspace" / "shop", "file.")
    os.mkdir(_raw(home / "data" / "workspace" / "shop" / "folder."))
    assert desktop_data.delete(home) == [] and not home.exists()


@pytest.mark.parametrize("written", ["{0}.", "{0}\\."])
def test_every_door_reads_the_data_folder_as_windows_does(carried: tuple[Portable, Path], written: str) -> None:
    program, home = carried
    _odd(home / "data" / "workspace" / "shop", "nul")
    _icacls(home, "/grant", "*S-1-1-0:(OI)(CI)R")
    carried_data.take_over(program.root, Path(written.format(home)))
    assert ";;;WD)" not in private_folders.access_list(home) and home_marker.read(home) and _aside(home).is_dir()
    private_folders.make_private_folder(Path(f"{home}.") / "backups", exist_ok=True)
    assert private_folders.closed_folders(Path(written.format(home)), repair=True) == []
    assert desktop_data.delete(Path(written.format(home))) == [] and not home.exists()


def test_a_path_that_windows_reads_as_a_device_is_left_as_it_is() -> None:
    assert long_paths.deep("C:\\a\\nul") == "\\\\?\\C:\\a\\nul" and long_paths.deep(Path("C:/a/x.")) == "\\\\?\\C:\\a\\x."
    assert long_paths.given(Path("C:/a./b.")) == Path("C:/a/b") and long_paths.given(Path("C:/a/nul")) == Path("C:/a/nul")


# --- nothing between the first and the last change ends in an error that says nothing --------------------------------------
def test_a_file_whose_rights_cannot_be_changed_is_seen_before_anything_is_changed(carried: tuple[Portable, Path]) -> None:
    program, home = carried
    file = _write(home / "data" / "workspace" / "shop" / "file.txt", "x")
    _icacls(file, "/inheritance:r", "/grant:r", "*S-1-3-4:(R)", "*S-1-1-0:(R)")  # the owner, too, may only read
    if elevated():  # an administrator may change these rights: then the file is taken over whole
        _open(program)
        assert file.read_text(encoding="utf-8") == "x" and not private_folders._has_own_rights(file)
        return
    before = _state(home)
    with pytest.raises(DesktopError, match="DATA_OF_ANOTHER_ACCOUNT"):
        _open(program)
    assert _state(home) == before


def test_a_copy_whose_files_are_read_only_is_taken_over(carried: tuple[Portable, Path]) -> None:
    program, home = carried
    _write(program.root / "postgres" / "component.json", json.dumps({"postgresql": {"version": "18.7"}, "files": {"digest": "x"}}))
    cluster = home / "data" / "postgres" / "18"
    for name in ("PG_VERSION", "postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf"):
        _write(cluster / name, "18")
    _write(home / "config" / "control.token", "old")
    _write(home / "state" / "x", "x")
    for path in home.rglob("*"):
        if path.is_file():
            path.chmod(stat.S_IREAD)
    carried_data.take_over(program.root, home)
    assert "listen_addresses" in (cluster / "postgresql.conf").read_text(encoding="utf-8") and not (home / "config" / "control.token").exists()
    assert read_config(config_file(home))["PADOS_API_PORT"] == "9"


@pytest.mark.parametrize("name", ["config/control.token", "pados-home.json", "data/postgres/18/pg_hba.conf"])
def test_a_folder_in_the_place_of_a_file_is_seen_before_anything_is_changed(carried: tuple[Portable, Path], name: str) -> None:
    program, home = carried
    _write(program.root / "postgres" / "component.json", json.dumps({"postgresql": {"version": "18.7"}, "files": {"digest": "x"}}))
    _write(home / "data" / "postgres" / "18" / "PG_VERSION", "18")
    (home / name).unlink(missing_ok=True)
    _write(home / name / "x", "x")
    before = _state(home)
    with pytest.raises(DesktopError, match="DATA_PATH_NOT_USABLE") as refused:
        _open(program)
    assert refused.value.detail == name and _state(home) == before


def test_a_folder_of_pados_is_the_same_in_capital_letters(carried: tuple[Portable, Path], outside: Path) -> None:
    """Windows makes no difference, and neither does PADOS when it uses them."""
    program, home = carried
    _write(home / "data" / "local" / "settings.json", "{}")
    _write(home / "data" / "local" / "providers.json", "{}")
    _write(home / "data" / "workspace" / "shop" / "file.txt", "mine")
    _link(home / "data" / "workspace" / "shop" / "a", outside)
    for name in ("config/pados.env", "config", "data/local/settings.json", "data/local", "data/workspace", "data", "runtime", "backups"):
        if (home / name).exists():
            (home / name).rename((home / name).with_name(Path(name).name.upper()))
    said = _open(program)["new_place"]
    assert said["projects"] == ["shop"] and "pados runtime" in said["left_out"]
    assert (home / "data" / "workspace" / "shop" / "file.txt").read_text(encoding="utf-8") == "mine" and read_config(config_file(home))["PADOS_API_PORT"] == "9"
    assert not is_link(home / "data" / "workspace" / "shop" / "a") and is_link(_aside(home) / "data" / "workspace" / "shop" / "a")
