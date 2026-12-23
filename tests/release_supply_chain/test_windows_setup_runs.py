"""The real setup program and uninstaller with a small stand-in for PADOS: damaged, half-copied and running installations.
Everything is in a temporary folder, with a random name in the Start menu and in the list of programs."""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "packages" / "installer"
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not list((INSTALLER / "cache").glob("nsis-*.conda")),
                                reason="needs Windows and the pinned NSIS (packages/installer/build_installer.py fetches it)")
FOLDERS = ("node", "cli", "package", "postgres")
SYSTEM = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"


@pytest.fixture(scope="module")
def setups(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    sys.path.insert(0, str(INSTALLER))
    try:
        import build_installer
    finally:
        sys.path.remove(str(INSTALLER))
    work, made = tmp_path_factory.mktemp("setup"), {}
    for version in ("1.0.0", "2.0.0"):
        stage = work / version / "stage"
        for name in FOLDERS:
            (stage / name).mkdir(parents=True)
            (stage / name / "version.txt").write_text(version, encoding="ascii")
        python = stage / "package" / "runtime" / "python"
        python.mkdir(parents=True)
        (python / "pythonw.exe").write_bytes(b"MZ truncated")  # a program that cannot run
        (stage / "LICENSE").write_text("x", encoding="ascii")
        build_installer.write_icon(stage / "pados.ico")
        made[version] = work / f"{version}.exe"
        build_installer.write_setup(stage, made[version], version, work / version, fast=True)
    return made


class Installation:
    def __init__(self, setups: dict[str, Path], root: Path) -> None:
        self.setups, self.app = setups, f"PADOS-test-{secrets.token_hex(4)}"
        self.program, self.home = root / "program", root / "home"
        self.menu = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / self.app

    def install(self, version: str, folder: Path | None = None) -> int:
        line = f'"{self.setups[version]}" /S /APPID={self.app} /HOME={self.home} /D={folder or self.program}'
        return subprocess.run(line, timeout=300, check=False).returncode

    def uninstall(self, *options: str) -> int:
        line = f'"{self.program}\\uninstall.exe" /S {" ".join(options)} _?={self.program}'
        return subprocess.run(line, timeout=300, check=False).returncode

    def versions(self) -> set[str]:
        return {(self.program / name / "version.txt").read_text(encoding="ascii") for name in FOLDERS}

    def registered(self) -> bool:
        import winreg

        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{self.app}"))
        except FileNotFoundError:
            return False
        return True


@pytest.fixture
def made(setups: dict[str, Path], tmp_path: Path) -> Iterator[Installation]:
    installation = Installation(setups, tmp_path)
    yield installation
    if (installation.program / "uninstall.exe").is_file():
        installation.uninstall()


def test_a_damaged_installation_is_repaired_and_uninstalled(made: Installation) -> None:
    assert made.install("1.0.0") == 0 and made.versions() == {"1.0.0"}
    assert made.install("2.0.0") == 0 and made.versions() == {"2.0.0"}  # pythonw.exe cannot run, and nothing runs
    (made.program / "install.txt").unlink()
    assert made.install("2.0.0") == 0  # also without the record; the data folder is known from the registry
    assert f"home={made.home}" in (made.program / "install.txt").read_text(encoding="utf-16")
    assert made.uninstall() == 0
    assert not made.registered() and not made.menu.exists()
    assert not made.program.exists() or [path.name for path in made.program.iterdir()] == ["uninstall.exe"]


def test_a_damaged_program_keeps_the_data_and_says_so(made: Installation) -> None:
    assert made.install("1.0.0") == 0
    (made.home / "config").mkdir(parents=True)
    (made.home / "config" / "pados.env").touch()
    assert made.uninstall("/DELETEDATA=yes") == 3
    assert (made.home / "config" / "pados.env").is_file() and not made.registered()


def test_a_killed_upgrade_gives_the_complete_old_version_back_first(made: Installation) -> None:
    assert made.install("1.0.0") == 0
    (made.program / "setup.pending").touch()  # killed after two folders were moved and one was half copied
    for name in ("node", "cli"):
        (made.program / name).rename(made.program / f"{name}.old")
    (made.program / "node").mkdir()
    busy = made.program / "postgres" / "ping.exe"
    shutil.copyfile(SYSTEM / "PING.EXE", busy)
    running = subprocess.Popen([str(busy), "-n", "120", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        assert made.install("2.0.0") == 2 and made.uninstall() == 2  # something runs from the folder
        assert (made.program / "node.old" / "version.txt").is_file()
    finally:
        running.kill()
        running.wait()
    held = (made.program / "postgres" / "version.txt").open("rb")  # the new version cannot be put there
    try:
        assert made.install("2.0.0") == 2
    finally:
        held.close()
    assert made.versions() == {"1.0.0"}
    assert made.install("2.0.0") == 0 and made.versions() == {"2.0.0"}
    assert not (made.program / "setup.pending").exists() and not list(made.program.glob("*.old"))


def test_a_first_setup_that_was_killed_can_be_uninstalled(made: Installation) -> None:
    assert made.install("1.0.0") == 0
    (made.program / "setup.pending").touch()
    for name in ("cli", "postgres"):
        (made.program / name).rename(made.program.parent / name)
    assert made.uninstall() == 0 and not made.registered()


def test_entries_of_the_user_in_the_start_menu_stay(made: Installation) -> None:
    assert made.install("1.0.0") == 0
    own = made.menu / "mine.lnk"
    own.touch()
    try:
        assert made.uninstall() == 0
        assert [path.name for path in made.menu.iterdir()] == ["mine.lnk"]
    finally:
        own.unlink()
        made.menu.rmdir()


def test_a_folder_below_one_that_other_accounts_can_change_is_refused(made: Installation) -> None:
    shared = Path(os.environ.get("PUBLIC", "C:/Users/Public")) / made.app  # inherits rights of every account
    shared.mkdir()
    try:
        subprocess.run([str(SYSTEM / "icacls.exe"), str(shared), "/grant", "*S-1-5-32-545:(OI)(CI)M"], capture_output=True, check=True)
        assert made.install("1.0.0", shared / "PADOS") == 2
        assert made.install("1.0.0", shared / "missing" / "PADOS") == 2
        detour = Path(os.environ["USERPROFILE"]) / ".." / "Public" / made.app / "PADOS"
        assert made.install("1.0.0", detour) == 2
        assert list(shared.iterdir()) == [] and not made.registered()
    finally:
        shared.rmdir()
