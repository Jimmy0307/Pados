# SPDX-License-Identifier: AGPL-3.0-only
"""A program can keep a file in its memory without having it open any more. Windows then refuses to write over the file with an error for which
Python has only "Invalid argument". The acceptance run judges such a refusal by the same rule as one for an open file."""
from __future__ import annotations

import errno
import time
from pathlib import Path

import pytest

from tests.release_supply_chain import test_held_files as open_files
from tests.release_supply_chain import windows_program as made
from tests.release_supply_chain.test_held_files import Holder, _file, _run, own, pytestmark, quiet

__all__ = ["hold_mapped", "own", "pytestmark", "quiet"]  # fixtures of the other module

# Only the view stays: both handles are closed. Then it lets go and lives on, as a service does.
MAP = ("import ctypes, sys, time; from ctypes import c_void_p as p; k = ctypes.windll.kernel32;"
       "k.CreateFileW.restype = k.CreateFileMappingW.restype = k.MapViewOfFile.restype = p;"
       "file = p(k.CreateFileW(sys.argv[1], -2147483648, 7, None, 3, 0, None));"
       "section = p(k.CreateFileMappingW(file, None, 2, 0, 0, None)); view = p(k.MapViewOfFile(section, 4, 0, 0, 0));"
       "k.CloseHandle(section); k.CloseHandle(file); print('open' if view.value else 'no view', flush=True);"
       "time.sleep(float(sys.argv[2])); k.UnmapViewOfFile(view); time.sleep(60)")


@pytest.fixture
def hold_mapped(monkeypatch: pytest.MonkeyPatch, hold: Holder) -> Holder:
    monkeypatch.setattr(open_files, "HOLD", MAP)
    monkeypatch.setattr(open_files, "LET_GO", "")
    return hold


hold = open_files.hold


def _cut(path: Path) -> None:
    path.write_bytes(b"cut")


def test_this_is_the_refusal_that_python_cannot_name(tmp_path: Path, hold_mapped: Holder) -> None:
    path = _file(tmp_path)
    holder = hold_mapped(path, 30)
    with pytest.raises(OSError, match="Invalid argument") as raised:
        _cut(path)
    assert (raised.value.errno, raised.value.winerror) == (errno.EINVAL, None) and not isinstance(raised.value, PermissionError)
    found = made.module("held_files").holders(path)
    assert [(one["pid"], one["name"]) for one in found] == [(holder, "python.exe")], "Windows names it, although it has no handle"


def test_it_waits_for_a_mapping_of_others(tmp_path: Path, hold_mapped: Holder) -> None:
    run, path = _run(), _file(tmp_path)
    holder = hold_mapped(path, 1.5)
    made.module("held_files").change(run, path, _cut)
    (note,) = run.held
    assert path.read_bytes() == b"cut" and (note["result"], note["windows_error"]) == ("WAITED", 1224) and 0.5 < note["seconds"] < 30
    assert [one["pid"] for one in note["holders"]] == [holder]


def test_a_mapping_of_the_installation_is_a_failure_at_once(tmp_path: Path, hold_mapped: Holder, own: str) -> None:
    run, path = _run(), _file(tmp_path)
    ours = hold_mapped(path, 30, own)
    held, began = made.module("held_files"), time.monotonic()
    with pytest.raises(held.FileHeld, match="a program of the installation has it open"):
        held.change(run, path, _cut)
    assert time.monotonic() - began < 10 and path.read_bytes() == b"whole"
    assert run.held[0]["result"] == "FAILED" and [one["pid"] for one in run.held[0]["holders"]] == [ours]


def test_a_mapping_of_others_that_stays_is_a_failure(tmp_path: Path, hold_mapped: Holder) -> None:
    run, path = _run(), _file(tmp_path)
    hold_mapped(path, 30)
    held = made.module("held_files")
    with pytest.raises(held.FileHeld, match="refused for too long"):
        held.change(run, path, _cut, seconds=1)
    assert path.read_bytes() == b"whole"


def test_a_mapping_that_nobody_can_name_follows_the_rule_for_it(tmp_path: Path, hold_mapped: Holder, own: str,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """A program of the installation runs, and has another file."""
    run, path, other = _run(), _file(tmp_path), tmp_path / "other"
    other.write_bytes(b"x")
    hold_mapped(other, 60, own)
    hold_mapped(path, 30)
    held = made.module("held_files")
    monkeypatch.setattr(held, "holders", lambda path: [])
    with pytest.raises(held.FileHeld, match="holder not named, and programs of the installation were running"):
        held.change(run, path, _cut)
    assert path.read_bytes() == b"whole"


def test_any_other_invalid_argument_is_an_error_and_no_refusal(tmp_path: Path, hold_mapped: Holder) -> None:
    """Also right after a real one: the number that Windows gave for that must not count for the next error."""
    run, path, held = _run(), _file(tmp_path), made.module("held_files")
    hold_mapped(path, 30)

    def another(file: Path) -> None:
        raise OSError(errno.EINVAL, "Invalid argument", str(file))

    for action in (another, lambda file: (file.parent / "a?b").write_bytes(b"")):
        with pytest.raises(OSError, match="Invalid argument"):
            _cut(path)
        with pytest.raises(OSError, match="Invalid argument") as raised:
            held.change(run, path, action)
        assert not isinstance(raised.value, held.FileHeld)
    assert run.held == []
