# SPDX-License-Identifier: AGPL-3.0-only
"""How the acceptance of the setup shows that it did not touch the PADOS of the person who runs it."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

ACCEPTANCE = Path(__file__).resolve().parents[2] / "packages" / "installer" / "acceptance"
sys.path.insert(0, str(ACCEPTANCE))

import variants  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the setup for Windows")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    for name in ("folder", "other"):
        (tmp_path / "home" / name).mkdir(parents=True)
    for number in range(30):  # so many that Windows says 4096 or more for the folder
        (tmp_path / "home" / "folder" / f"a file with a long name {number}").write_text("x", encoding="ascii")
    (tmp_path / "home" / "file.txt").write_text("x", encoding="ascii")
    return tmp_path / "home"


def test_an_unchanged_folder_is_the_same_whichever_way_windows_is_asked(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Python asks by the name of a folder and gets 4096. When that fails once, it opens the folder and gets 0 (seen 2026-12-26)."""
    before, stat = variants.entries("own_home", home), Path.stat
    assert (home / "folder").stat().st_size > 0

    def opened(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        found = stat(path, follow_symlinks=follow_symlinks)
        return os.stat_result((*found[:6], 0, *found[7:]), {"st_mtime_ns": found.st_mtime_ns}) if path.name == "folder" else found

    monkeypatch.setattr(Path, "stat", opened)
    assert (home / "folder").stat().st_size == 0
    assert variants.entries("own_home", home) == before


def _rights(home: Path) -> None:
    subprocess.run(["icacls", str(home / "other"), "/grant", "*S-1-1-0:R"], check=True, capture_output=True)


def _same_time(home: Path) -> None:
    before = (home / "folder").stat()
    (home / "folder" / "more").write_text("x", encoding="ascii")
    os.utime(home / "folder", ns=(before.st_atime_ns, before.st_mtime_ns))


CHANGES: dict[str, tuple[Callable[[Path], object], str]] = {
    "a new file": (lambda home: (home / "folder" / "more").write_text("x", encoding="ascii"), "own_home/folder"),
    "a file less": (lambda home: next((home / "folder").iterdir()).unlink(), "own_home/folder"),
    "another content": (lambda home: (home / "file.txt").write_text("yy", encoding="ascii"), "own_home/file.txt"),
    "other rights": (_rights, "own_home/other"),
    "a time that was set back": (_same_time, "own_home/folder"),
    "a new folder": (lambda home: (home / "new").mkdir(), "own_home/new")}


@pytest.mark.parametrize("change", CHANGES)
def test_a_change_is_seen_and_named(home: Path, change: str) -> None:
    before = variants.entries("own_home", home)
    time.sleep(0.05)
    action, named = CHANGES[change]
    action(home)
    after = variants.entries("own_home", home)
    assert {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)} == {named}


def test_reading_changes_nothing_and_a_missing_folder_is_said(home: Path) -> None:
    before = variants.entries("own_home", home)
    time.sleep(0.05)
    assert [path.read_bytes() for path in home.rglob("*") if path.is_file()] and variants.entries("own_home", home) == before
    assert variants.entries("own_home", home / "gone") == {"own_home": "ABSENT"}
