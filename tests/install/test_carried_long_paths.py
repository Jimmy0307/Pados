# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811  (pytest takes the imported fixtures by their names)
"""Long paths in ``PADOS-Data`` on a Windows that has not switched them on, which is the default.

Windows allows them only when the computer has the setting and the program says in its manifest that it knows them. So a Python whose manifest
says no meets the same limits on every computer, and no setting is touched."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pados.identity import long_paths, private_folders
from pados.install import carried_data
from pados.install.desktop import DesktopError
from tests.install.test_carried_data import Asked, Portable, _open, _state, _write, asked, carried, pytestmark  # noqa: F401

SOURCES = Path(__file__).resolve().parents[2]
_YES, _NO = b"\r\n    </windowsSettings>", b"\r\n   </windowsSettings>"


@pytest.fixture
def without_long_paths(tmp_path: Path) -> Path:
    folder, base = tmp_path / "python", Path(sys.base_prefix)
    folder.mkdir()
    program = (base / "python.exe").read_bytes()
    assert program.count(b">true</longPathAware>") == 1 and program.count(_YES) == 1
    (folder / "python.exe").write_bytes(program.replace(b">true</longPathAware>", b">false</longPathAware>").replace(_YES, _NO))
    assert (folder / "python.exe").stat().st_size == len(program)
    for library in (*base.glob("python3*.dll"), *base.glob("vcruntime*.dll")):
        shutil.copyfile(library, folder / library.name)
    return folder / "python.exe"


def test_long_paths_are_carried_moved_again_and_deleted_without_the_setting_of_windows(
        carried: tuple[Portable, Path], without_long_paths: Path, tmp_path: Path) -> None:
    program, home = carried
    outside = tmp_path / "outside"
    _write(outside / "file.txt", "not of PADOS")
    path = [str(SOURCES / "src"), str(SOURCES), *(item for item in sys.path if item.endswith("site-packages"))]
    environment = {**os.environ, "PYTHONHOME": sys.base_prefix, "PYTHONPATH": os.pathsep.join(path)}
    ended = subprocess.run([str(without_long_paths), "-m", "tests.install.long_path_steps", str(program.root), str(outside)],
                           cwd=SOURCES, env=environment, capture_output=True, text=True, encoding="utf-8")
    assert ended.returncode == 0, ended.stderr
    said = json.loads(ended.stdout)
    assert said == {"plain_paths_end_at_259": True, "looked_at": True, "stayed": True, "put_aside": True, "rights": [], "second_move": True, "left": [], "outside": "not of PADOS"}


def test_a_path_that_cannot_be_handled_has_its_own_name_and_nothing_is_changed(
        carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    program, home = carried
    _write(home / "data" / "artifacts" / ("a" * 60) / "file.txt", "x")
    before = _state(home)
    longest = len(long_paths.deep(home / "data" / "artifacts" / ("a" * 60) / "file.txt"))
    with monkeypatch.context() as short:
        short.setattr(carried_data, "_LONGEST", longest + 21)  # it is there, and there is no room for "before-<time>\"
        with pytest.raises(DesktopError, match="DATA_PATH_NOT_USABLE") as refused:
            _open(program)
    assert refused.value.detail.startswith("data/artifacts/aaa") and _state(home) == before


@pytest.mark.parametrize(("error", "code"), [(OSError(22, "no", "x", 123), "DATA_PATH_NOT_USABLE"), (FileNotFoundError(2, "no", "x", 3), "DATA_PATH_NOT_USABLE"),
                                             (PermissionError(13, "no", "x", 5), "DATA_OF_ANOTHER_ACCOUNT")])
def test_only_a_refusal_of_windows_means_another_account(
        carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch, error: OSError, code: str) -> None:
    program, home = carried
    odd = _write(home / "data" / "artifacts" / "odd", "x")
    real = private_folders._owner

    def owner(path: Path) -> str:
        if path == odd:
            raise error
        return str(real(path))

    monkeypatch.setattr(private_folders, "_owner", owner)
    with pytest.raises(DesktopError, match=code):
        _open(program)


def test_a_name_that_is_found_is_taken_as_it_is_written(tmp_path: Path) -> None:
    odd = Path(f"\\\\?\\{tmp_path}\\home\\x.")
    odd.mkdir(parents=True)
    (odd / "in the odd one").write_text("x", encoding="ascii")
    (tmp_path / "home" / "x").mkdir()
    found = {path.relative_to(tmp_path).as_posix(): entry.path for path, entry in long_paths.below(tmp_path / "home.")}
    assert set(found) == {"home./x.", "home./x", "home./x./in the odd one"} and found["home./x."] == str(odd)
    shutil.rmtree(odd)


def test_a_given_path_is_the_one_that_windows_means() -> None:
    """A given path means what it means to every other program: Windows drops a dot at the end of a name."""
    assert long_paths.deep(Path("C:/a./b.")) == long_paths.deep("C:\\a\\b") == "\\\\?\\C:\\a\\b"
    assert long_paths.deep("\\\\server\\share\\a") == "\\\\?\\UNC\\server\\share\\a"
    assert long_paths.deep(long_paths.deep(Path("C:/a"))) == "\\\\?\\C:\\a"
    assert long_paths.deep(Path("C:/a/../b")) == "\\\\?\\C:\\b" and long_paths.deep("x") == "\\\\?\\" + os.path.abspath("x")
