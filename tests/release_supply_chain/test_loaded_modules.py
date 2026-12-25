# SPDX-License-Identifier: AGPL-3.0-only
"""The proof of the acceptance run that PADOS loads only its own files and those of Windows, with made-up lists."""
from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.release_supply_chain.windows_program import module

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows paths")
PROGRAM, WINDOWS = Path("C:/made-up/PADOS"), Path("C:/Windows")


def test_the_cpp_runtime_of_windows_is_not_accepted() -> None:
    modules = module("loaded_modules")
    fine = [str(PROGRAM / "python" / "msvcp140.dll"), "C:\\Windows\\System32\\kernel32.dll", "C:\\Windows\\System32\\msvcp_win.dll", "C:\\Windows\\Globalization\\sort.nls"]
    assert modules.judge(fine, (PROGRAM,), WINDOWS, frozenset()) == {"pados": 1, "windows": 2, "pushed_in_by_other_software": []}
    with pytest.raises(modules.ForeignModule, match="msvcp140"):
        modules.judge(["C:\\Windows\\System32\\msvcp140.dll"], (PROGRAM,), WINDOWS, frozenset())


def test_a_virus_scanner_is_known_by_the_list_of_windows_and_by_its_exact_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """A standard account cannot see that programs of other accounts have it, too."""
    modules, scanner = module("loaded_modules"), "C:\\ProgramData\\made-up\\Scanner.dll"
    monkeypatch.setattr(modules, "virus_scanners", lambda: frozenset({scanner.casefold()}))
    for path in (scanner, scanner.upper(), "C:\\ProgramData\\other\\..\\made-up\\Scanner.dll"):
        assert modules.judge([path], (PROGRAM,), WINDOWS, frozenset())["pushed_in_by_other_software"] == ["scanner.dll"]
    with pytest.raises(modules.ForeignModule):  # PADOS names a file like that: then this one could be loaded instead of ours
        modules.judge([scanner], (PROGRAM,), WINDOWS, frozenset({"scanner.dll"}))
    for beside in ("C:\\ProgramData\\made-up\\other.dll", "C:\\ProgramData\\made-up\\x\\Scanner.dll", "C:\\ProgramData\\Scanner.dll"):
        with pytest.raises(modules.ForeignModule):
            modules.judge([beside], (PROGRAM,), WINDOWS, frozenset())
    monkeypatch.setattr(modules, "virus_scanners", frozenset)
    with pytest.raises(modules.ForeignModule):
        modules.judge([scanner], (PROGRAM,), WINDOWS, frozenset())


def test_the_list_of_virus_scanners_is_read_as_windows_writes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a made-up registry: no test writes into the real one."""
    import winreg

    modules, listed = module("loaded_modules"), "SOFTWARE\\Microsoft\\AMSI\\Providers"
    values = {listed: "", "SOFTWARE\\Classes\\CLSID\\{1}\\InprocServer32": '"%SystemRoot%\\made-up\\Scanner.dll"'}

    @contextlib.contextmanager
    def opened(machine: int, path: str) -> Iterator[str]:
        assert machine == winreg.HKEY_LOCAL_MACHINE  # only administrators write there
        if path not in values:
            raise FileNotFoundError(path)
        yield path

    monkeypatch.setattr(winreg, "OpenKey", opened)
    monkeypatch.setattr(winreg, "QueryInfoKey", lambda _key: (2, 0, 0))
    monkeypatch.setattr(winreg, "EnumKey", lambda _key, index: ("{2}", "{1}")[index])  # {2} names no file
    monkeypatch.setattr(winreg, "QueryValueEx", lambda key, _name: (values[key], winreg.REG_EXPAND_SZ))
    expected = str(Path(os.environ["SYSTEMROOT"]) / "made-up" / "Scanner.dll").casefold()
    assert modules.virus_scanners() == frozenset({expected})
    del values[listed]
    assert modules.virus_scanners() == frozenset()


def test_a_foreign_file_counts_as_pushed_in_only_if_pados_does_not_name_it_and_others_have_it() -> None:
    modules = module("loaded_modules")
    here = str(Path(sys.base_prefix) / f"python{sys.version_info.major}{sys.version_info.minor}.dll")  # this process has it loaded
    with pytest.raises(modules.ForeignModule):
        modules.judge([here], (PROGRAM,), WINDOWS, frozenset({Path(here).name.lower()}))
    with pytest.raises(modules.ForeignModule):
        modules.judge(["C:\\elsewhere\\nobody-has-this.dll"], (PROGRAM,), WINDOWS, frozenset())
    assert modules.judge([here], (PROGRAM,), WINDOWS, frozenset())["pushed_in_by_other_software"] == [Path(here).name.lower()]


def test_a_new_native_file_that_nobody_tries_is_found(tmp_path: Path) -> None:
    modules = module("loaded_modules")
    names = ("python/a.pyd", "node/New.dll", "PADOS.exe", "node/node.exe")
    for name in (*names, "readme.txt"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).touch()
    tried, reasons = [tmp_path / "python" / "A.PYD", tmp_path / "node" / "node.exe", WINDOWS / "kernel32.dll"], {"PADOS.exe": "another step"}
    with pytest.raises(modules.NotCovered, match="node/new.dll"):
        modules.check_covered(tmp_path, tried, reasons)
    modules.check_covered(tmp_path, [*tried, tmp_path / "node" / "New.dll"], reasons)
    with pytest.raises(modules.NotCovered, match="gone.exe"):
        modules.check_covered(tmp_path, [*tried, tmp_path / "node" / "New.dll"], {**reasons, "gone.exe": "an old reason"})
