# SPDX-License-Identifier: AGPL-3.0-only
"""Real folders of the administrators, as an earlier version made them in a process with administrator rights. Such a process is needed to
make them: the hosted Windows runner has one, and packaging.yml fails there when one of these tests is skipped."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from pados.identity import private_folders
from pados.identity.private_folders import closed_folders, make_private_folder
from pados.install import desktop
from tests.install.test_closed_folders import _elevated, _options
from tests.install.test_desktop import FakeProgram, _installed, program

__all__ = ["program"]  # a fixture of the other module
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not _elevated(), reason="needs a process with administrator rights")


def _old_folder(folder: Path) -> Path:
    """What Python makes for mode 0700. Windows can be set up so that the account owns it; then the group is named here."""
    folder.mkdir(mode=0o700)
    subprocess.run(["icacls", str(folder), "/setowner", "*S-1-5-32-544"], check=True, capture_output=True)
    assert private_folders._is_of_administrators(private_folders.access_list(folder)), private_folders.access_list(folder)
    return folder


def _has_the_account(folder: Path) -> bool:
    """The same entries as a new folder of PADOS has: Windows writes some accounts as two letters and not as a number."""
    new = folder.with_name("new-for-comparison")
    make_private_folder(new)
    first, second = (set(re.findall(r"\([^()]*\)", private_folders.access_list(path))) for path in (folder, new))
    new.rmdir()
    return first == second and len(first) == 3


def test_an_elevated_run_repairs_what_an_earlier_one_left(tmp_path: Path) -> None:
    make_private_folder(tmp_path / "home")
    old = _old_folder(tmp_path / "home" / "backups")
    assert closed_folders(tmp_path / "home", repair=True) == [] and _has_the_account(old)


def test_a_start_of_pados_as_administrator_repairs_it(program: FakeProgram) -> None:
    home = _installed(program, "a", "a")
    (home / "backups").rmdir()
    old = _old_folder(home / "backups")
    assert desktop.cmd_start(program, _options())["status"] == "RUNNING" and _has_the_account(old)
