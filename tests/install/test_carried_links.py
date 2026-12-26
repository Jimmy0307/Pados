# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811  (pytest takes the imported fixtures by their names)
"""Packages of a project are often links (pnpm). In data that was carried, each such link is put aside as it is, and never followed."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from pados.identity import private_folders
from pados.install import carried_data, desktop_data, home_marker, moved_home
from pados.install.data_place import is_link
from pados.install.desktop import DesktopError
from tests.install.test_carried_allow_list import _aside
from tests.install.test_carried_data import Asked, Portable, _icacls, _open, _write, asked, carried, pytestmark  # noqa: F401

PACKAGES = "data/workspace/shop-1a2b/node_modules"
RESTORED = "data/restored-20260101000000/projects/shop-1a2b/node_modules"  # where the projects lie after "pados restore --activate"
in_projects = pytest.mark.parametrize("packages", [PACKAGES, RESTORED])


def _named(packages: str) -> str:
    return packages.removeprefix("data/").removeprefix("workspace/").removesuffix("/node_modules")


def _link(link: Path, target: Path) -> Path:
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    return link


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """What a link leads to. It has rights of its own, as every folder of somebody else can have."""
    folder = tmp_path / "outside"
    _write(folder / "deep" / "file.txt", "not of PADOS")
    _write(folder / "read-only.txt", "not of PADOS").chmod(0o444)
    _icacls(folder / "deep", "/grant", "*S-1-1-0:(OI)(CI)R")
    return folder


def _look(folder: Path) -> dict[str, tuple[str, bytes, int]]:
    return {str(path): (private_folders.access_list(path), path.read_bytes() if path.is_file() else b"", path.stat().st_mtime_ns)
            for path in (folder, *sorted(folder.rglob("*")))}


@in_projects
def test_a_link_in_a_project_goes_aside_as_a_link_and_the_project_is_named(carried: tuple[Portable, Path], outside: Path, packages: str) -> None:
    program, home = carried
    _link(home / packages / "a", outside)
    _link(home / packages / ".pnpm" / "a@1" / "node_modules" / "b", outside)
    _link(home / "data" / "workspace" / "other" / "gone", outside.parent / "is not there")
    _write(home / packages / "real" / "index.js", "x")
    _icacls(home, "/grant", "*S-1-1-0:(OI)(CI)R")  # so that PADOS gives the whole folder other rights
    assert ";;;WD)" in private_folders.access_list(home / packages / "real")
    before = _look(outside)
    said = _open(program)["new_place"]
    assert said["projects"] == ["other", _named(packages)] and _look(outside) == before
    assert ";;;WD)" not in private_folders.access_list(home / packages / "real")
    assert not any(is_link(path) for path in (home / "data").rglob("*")) and (home / packages / "real" / "index.js").is_file()
    for name in (f"{packages}/a", f"{packages}/.pnpm/a@1/node_modules/b", "data/workspace/other/gone"):
        assert is_link(_aside(home) / name)


@in_projects
def test_neither_a_second_move_nor_deleting_the_data_follows_what_was_put_aside(
        carried: tuple[Portable, Path], outside: Path, tmp_path: Path, asked: Asked, packages: str) -> None:
    program, home = carried
    _link(home / packages / "a", outside)
    before = _look(outside)
    _open(program)
    moved_home.was_told(home)
    there = Portable(program.root.rename(tmp_path / "c"))
    home = there.root / moved_home.FOLDER
    assert "projects" not in (_open(there)["new_place"] or {}) and _look(outside) == before and len(asked) == 2
    assert desktop_data.delete(home) == [] and not home.exists() and _look(outside) == before


@pytest.mark.parametrize("where", ["data/workspace/shop", "data/workspace", "data/artifacts/a/b/link", "data/postgres/18/base/1/link", "models/x/link",
                                   "backups/a/link", "data/restored-20260101000000/link", "data/restored-20260101000000/projects",
                                   "data/restored-20260101000000/projects/shop", "data/restored-20260101000000/artifacts/a/link", "data/restored-1/projects/shop/link", "data/RESTORED-20260101000000/projects/shop/link",
                                   "data/restored-202601010000000/projects/shop/link", "data/restored-20260101000000/x/projects/shop/link",
                                   "cache/link", "before-20260101000000"])
def test_a_link_anywhere_else_is_refused_and_named(carried: tuple[Portable, Path], outside: Path, where: str) -> None:
    program, home = carried
    if (home / where).is_dir():
        (home / where).rmdir()
    link = _link(home / where, outside)
    inside = _link(home / PACKAGES / "a", outside) if where != "data/workspace" else None
    before = _look(outside)
    with pytest.raises(DesktopError, match="DATA_FOLDER_IS_A_LINK") as refused:
        _open(program)
    assert refused.value.detail == where and is_link(link) and (inside is None or is_link(inside)) and _look(outside) == before
    assert not list(home.glob("before-*/config"))


def test_a_project_and_its_earlier_copy_are_told_apart(carried: tuple[Portable, Path], outside: Path) -> None:
    program, home = carried
    _link(home / PACKAGES / "a", outside)
    _link(home / RESTORED / "a", outside)
    assert _open(program)["new_place"]["projects"] == ["restored-20260101000000/projects/shop-1a2b", "shop-1a2b"]
    assert is_link(_aside(home) / PACKAGES / "a") and is_link(_aside(home) / RESTORED / "a")


@in_projects
def test_a_stop_in_the_middle_still_names_the_projects(
        carried: tuple[Portable, Path], outside: Path, monkeypatch: pytest.MonkeyPatch, packages: str) -> None:
    program, home = carried
    _link(home / packages / "a", outside)
    _link(home / packages / "b", outside)
    replace = carried_data.replace_with_retry

    def ends(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
        if Path(source).name == "b":
            raise OSError("ended here")
        replace(source, target)

    with monkeypatch.context() as killed:
        killed.setattr(carried_data, "replace_with_retry", ends)
        with pytest.raises(OSError, match="ended here"):
            _open(program)
    path = home / "state" / "new-place.json"
    kept = json.loads(path.read_text(encoding="utf-8"))
    _write(path, json.dumps({**kept, "projects": [*kept["projects"], "text of somebody", "restored-1/projects/shop-1a2b", "../data", 5]}))
    assert _open(program)["new_place"]["projects"] == [_named(packages)], "only names of folders that are there"


def test_the_way_back_from_a_restore_ends_with_the_move_and_is_named(carried: tuple[Portable, Path]) -> None:
    program, home = carried
    _write(home / "config" / "activation.json", "{}")
    assert "pados restore --switch-back" in _open(program)["new_place"]["left_out"]
    assert (_aside(home) / "config" / "activation.json").is_file() and home_marker.read(home)
