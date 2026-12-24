# SPDX-License-Identifier: AGPL-3.0-only
"""The proof of the acceptance run that PADOS loads only its own files and those of Windows, with made-up lists."""
from __future__ import annotations

import sys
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


def test_a_foreign_file_counts_as_pushed_in_only_if_pados_does_not_name_it_and_others_have_it() -> None:
    modules = module("loaded_modules")
    here = str(Path(sys.base_prefix) / f"python{sys.version_info.major}{sys.version_info.minor}.dll")  # this process has it loaded
    with pytest.raises(modules.ForeignModule):
        modules.judge([here], (PROGRAM,), WINDOWS, frozenset({Path(here).name.lower()}))
    with pytest.raises(modules.ForeignModule):
        modules.judge(["C:\\elsewhere\\nobody-has-this.dll"], (PROGRAM,), WINDOWS, frozenset())
    assert modules.judge([here], (PROGRAM,), WINDOWS, frozenset())["pushed_in_by_other_software"] == [Path(here).name.lower()]
