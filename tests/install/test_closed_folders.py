# SPDX-License-Identifier: AGPL-3.0-only
"""``FOLDER_OF_ADMINISTRATORS``: from the refusal, on the way that PADOS advises, to a start that works.

A process without administrator rights cannot make a folder of the administrators, but it can take its own right away. The one start
as administrator is then this very program that also takes such a folder for one of theirs; everything else is real. Where the tests
run as administrator (the hosted runner) the folder is a real one."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from pados.identity import private_folders
from pados.install import desktop, desktop_texts, doctor
from pados.install.desktop import DesktopError
from tests.install.test_desktop import CALLS, FakeProgram, _installed, program

__all__ = ["program"]  # a fixture of the other module
ROOT = Path(__file__).resolve().parents[2]
SYSTEM, ADMINISTRATORS = "*S-1-5-18", "*S-1-5-32-544"
CODE = "FOLDER_OF_ADMINISTRATORS"
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="only Windows makes such folders")


def _elevated() -> bool:
    import ctypes

    return sys.platform == "win32" and bool(ctypes.windll.shell32.IsUserAnAdmin())


NORMAL = pytest.mark.skipif(_elevated(), reason="an administrator can open the folder")
ELEVATED = pytest.mark.skipif(not _elevated(), reason="needs administrator rights; the hosted Windows runner has them")


def _icacls(folder: Path, *what: str) -> None:
    subprocess.run(["icacls", str(folder), *what], check=True, capture_output=True)


@pytest.fixture
def close() -> Any:
    """Closes a folder for this account, and opens it again after the test, so that it can be cleared away."""
    closed: list[Path] = []

    def one(folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        closed.append(folder)
        _icacls(folder, "/inheritance:r", "/grant", f"{SYSTEM}:(OI)(CI)F", "/grant", f"{ADMINISTRATORS}:(OI)(CI)F")
        return folder

    yield one
    for folder in closed:
        _icacls(folder, "/reset")


def _options() -> argparse.Namespace:
    return argparse.Namespace(yes=False, json=True, no_browser=True, quiet=True)


def _as_administrator(program: FakeProgram, command: Callable[..., Any]) -> dict[str, Any]:
    with pytest.MonkeyPatch.context() as rights:
        rights.setattr(private_folders, "_is_of_administrators", lambda sddl: "(A;OICI;FA;;;BA)" in sddl)
        answer: dict[str, Any] = command(program, _options())
        return answer


@NORMAL
@pytest.mark.parametrize("name", ["backups", "state/desktop", "config", "data/workspace"])
@pytest.mark.parametrize("command", [desktop.cmd_open, desktop.cmd_start])
def test_one_start_as_administrator_and_the_next_normal_one_works(program: FakeProgram, close: Callable[[Path], Path], name: str,
                                                                  command: Callable[..., Any]) -> None:
    home = _installed(program, "a", "a")
    folder = close(home / name)
    with pytest.raises(DesktopError) as refusal:
        command(program, _options())
    assert refusal.value.code == CODE and str(folder) in refusal.value.detail and not CALLS, "nothing was started or changed"
    assert _as_administrator(program, command)["status"] == "RUNNING"
    CALLS.clear()
    assert command(program, _options())["status"] == "RUNNING" and CALLS[-1][0] == "up"
    assert os.listdir(folder) is not None


@NORMAL
def test_a_folder_that_pados_did_not_make_does_not_stop_it(program: FakeProgram, close: Callable[[Path], Path]) -> None:
    home = _installed(program, "a", "a")
    for name in ("mine", "data/mine", "backups/mine"):
        close(home / name)
    assert desktop.cmd_start(program, _options())["status"] == "RUNNING", "a start as administrator could not open these for good"


@NORMAL
def test_the_buttons_say_it_too(program: FakeProgram, close: Callable[[Path], Path], monkeypatch: pytest.MonkeyPatch,
                                capsys: pytest.CaptureFixture[str]) -> None:
    close(_installed(program, "a", "a") / "config")
    monkeypatch.setattr(desktop, "this_program", lambda: program)
    for command in ("status", "stop"):
        assert desktop.main([command, "--json"]) == 4
        assert json.loads(capsys.readouterr().out)["code"] == CODE


def _pados(home: Path, more: Path | None, *command: str) -> dict[str, Any]:
    """The command line with this Python. ``more``: a folder with a ``sitecustomize.py``."""
    search = os.pathsep.join(map(str, ([more] if more else []) + [ROOT / "src"]))
    kept = {key: value for key, value in os.environ.items() if not key.upper().startswith("PADOS_")}
    done = subprocess.run(["node", str(ROOT / "packages" / "cli" / "bin" / "pados.js"), *command, "--json", "--non-interactive"],
                          capture_output=True, encoding="utf-8", timeout=300, check=False,
                          env={**kept, "PADOS_HOME": str(home), "PADOS_CLI_DEV_PYTHON": sys.executable, "PADOS_CLI_DEV_APP": str(ROOT),
                               "PADOS_CLI_DEV_PYTHONPATH": search})
    answer: dict[str, Any] = json.loads(done.stdout)
    return answer


@NORMAL
@pytest.mark.parametrize("command", ["up", "update"])
def test_the_command_line_repairs_it_in_the_same_way(program: FakeProgram, close: Callable[[Path], Path], tmp_path: Path,
                                                     command: str) -> None:
    home = _installed(program, "a", "a")
    folder = close(home / "backups")
    refusal = _pados(home, None, command)
    assert refusal["code"] == CODE and "administrator" in refusal["action"], refusal
    (tmp_path / "rights").mkdir()
    (tmp_path / "rights" / "sitecustomize.py").write_text(
        "from pados.identity import private_folders\n"
        "private_folders._is_of_administrators = lambda sddl: '(A;OICI;FA;;;BA)' in sddl\n", encoding="ascii")
    assert _pados(home, tmp_path / "rights", "up")["code"] != CODE
    assert _pados(home, None, command)["code"] != CODE and os.listdir(folder) == []


@ELEVATED
def test_a_real_folder_of_administrators_is_repaired_by_the_start(program: FakeProgram) -> None:
    home = _installed(program, "a", "a")
    folder = home / "backups"
    folder.rmdir()
    folder.mkdir(mode=0o700)
    _icacls(folder, "/setowner", ADMINISTRATORS)
    assert private_folders._is_of_administrators(private_folders.access_list(folder)), private_folders.access_list(folder)
    assert desktop.cmd_start(program, _options())["status"] == "RUNNING"
    from pados.identity.fs_security import current_user_sid

    assert f"(A;OICI;FA;;;{current_user_sid()})" in private_folders.access_list(folder)


def test_everybody_gives_the_same_advice(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(private_folders, "closed_folders", lambda *_, **__: [tmp_path / "backups"])
    texts = {name: (ROOT / name).read_text(encoding="utf-8") for name in (
        "packages/cli/lib/errors.js", "docs/install/TROUBLESHOOTING.md", "docs/install/WINDOWS_INSTALLER.md")}
    texts["the page"] = desktop_texts.PAGE
    texts["pados doctor"] = f"{CODE} " + str(doctor.check_private_folders(tmp_path)[0]["action"])
    for name, text in texts.items():
        assert private_folders.REPAIR in " ".join(text.split()), name
    chinese = (ROOT / "docs/install/WINDOWS_INSTALLER.zh-TW.md").read_text(encoding="utf-8")
    assert private_folders.REPAIR_ZH in chinese.replace("\n  ", "") and private_folders.REPAIR_ZH in desktop_texts.PAGE
