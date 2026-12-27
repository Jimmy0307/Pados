"""The real setup program and uninstaller with a small stand-in for PADOS: damaged, half-copied and running installations.
Everything is in a temporary folder, with a random name in the Start menu and in the list of programs."""
from __future__ import annotations

import contextlib
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import psutil
import pytest

from tests.release_supply_chain import windows_program

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "packages" / "installer"
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not list((INSTALLER / "cache").glob("nsis-*.conda")),
                                reason="needs Windows and the pinned NSIS (python packages/installer/build_installer.py --fetch)")
FOLDERS = ("node", "cli", "package", "postgres")
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
PROGRAMS = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
SYSTEM = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"


def _remove_entries(app: str) -> None:
    """The entry in the list of programs, in the Start menu and for the start of Windows of exactly this test installation."""
    import winreg

    assert re.fullmatch(r"PADOS-test-[0-9a-f]{8}", app)
    with contextlib.suppress(FileNotFoundError):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"{UNINSTALL}\{app}")
    (PROGRAMS / "Startup" / f"{app}.lnk").unlink(missing_ok=True)
    if (PROGRAMS / app).is_dir():
        for path in (PROGRAMS / app).glob("*.lnk"):
            path.unlink()
        (PROGRAMS / app).rmdir()


def _command_lines() -> list[str]:
    lines = []
    for process in psutil.process_iter():
        with contextlib.suppress(psutil.Error, OSError):
            lines.append(" ".join(process.cmdline()).casefold())
    return lines


def _remove_entries_without_a_program() -> None:
    """Of a test run that was killed: pytest has deleted its folder since. An entry whose folder is there can belong to a run that works, and
    so can the one of an uninstaller at work: its folder is gone a moment before its entry."""
    import winreg

    at_work = _command_lines()

    names: list[str] = []
    with contextlib.suppress(FileNotFoundError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL) as entries:  # a new account has none
        names = [winreg.EnumKey(entries, number) for number in range(winreg.QueryInfoKey(entries)[0])]
    for name in names:
        if not re.fullmatch(r"PADOS-test-[0-9a-f]{8}", name):
            continue
        with contextlib.suppress(FileNotFoundError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{UNINSTALL}\{name}") as entry:
            folder = str(winreg.QueryValueEx(entry, "InstallLocation")[0])
            if Path(folder).exists() or any(folder.casefold() in line for line in at_work):
                continue
        _remove_entries(name)


@pytest.fixture(scope="module")
def setups(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    sys.path.insert(0, str(INSTALLER))
    try:
        import build_installer
        import build_launcher
        import file_list
    finally:
        sys.path.remove(str(INSTALLER))
    _remove_entries_without_a_program()
    work, made = tmp_path_factory.mktemp("setup"), {}
    for version in ("1.0.0", "2.0.0", "3.0.0"):
        stage = work / version / "stage"
        for name in FOLDERS:
            (stage / name).mkdir(parents=True)
            (stage / name / "version.txt").write_text(version, encoding="ascii")
        python = stage / "package" / "runtime" / "python"
        python.mkdir(parents=True)
        (python / "pythonw.exe").write_bytes(b"MZ truncated")  # a program that cannot run
        (stage / "LICENSE").write_text("x", encoding="ascii")
        build_installer.write_icon(stage / "pados.ico")
        for name in build_launcher.PROGRAMS:
            shutil.copyfile(build_launcher.current() / name, stage / name)
        file_list.write(stage, {"kernel32.dll"})
        if version == "3.0.0":  # a file that arrives in another state than the build left it
            (stage / "cli" / "version.txt").write_text("3.0.1", encoding="ascii")
        made[version] = work / f"{version}.exe"
        build_installer.write_setup(stage, made[version], version, work / version, fast=True)
    return made


@pytest.fixture(scope="module")
def answering(setups: dict[str, Path], tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Also a version "4.0.0" whose Python is a program that answers (stand_in/program.c)."""
    if not windows_program.can_build():
        pytest.skip("needs the C compiler")
    work = tmp_path_factory.mktemp("answering")
    stage = windows_program.make_stage(work / "stage", windows_program.compile_stand_in(work / "stand-in"), "4.0.0")
    windows_program.module("build_installer").write_setup(stage, work / "4.0.0.exe", "4.0.0", work / "work", fast=True)
    return {**setups, "4.0.0": work / "4.0.0.exe"}


class Installation:
    def __init__(self, setups: dict[str, Path], root: Path) -> None:
        self.setups, self.app = setups, f"PADOS-test-{secrets.token_hex(4)}"
        self.program, self.home = root / "program", root / "home"
        self.log = root / "temporary" / "PADOS-setup.log"
        self.log.parent.mkdir()
        self.menu = PROGRAMS / self.app
        self.autostart = PROGRAMS / "Startup" / f"{self.app}.lnk"

    def install(self, version: str, folder: Path | None = None, *options: str) -> int:
        line = f'"{self.setups[version]}" /S {" ".join(options)} /APPID={self.app} /HOME={self.home} /D={folder or self.program}'
        return subprocess.run(line, timeout=300, check=False, env=self.environment()).returncode

    def reason(self, lines: int = 1) -> str:
        """Why the last setup refused; it writes this also without a window."""
        return "\n".join(self.log.read_text(encoding="utf-16").splitlines()[-lines:]) if self.log.is_file() else ""

    def uninstall(self, *options: str) -> int:
        line = f'"{self.program}\\uninstall.exe" /S {" ".join(options)} _?={self.program}'
        return subprocess.run(line, timeout=300, check=False, env=self.environment()).returncode

    def uninstall_as_windows_does(self, *options: str, **more: str) -> int:
        """From a copy, as the uninstaller starts itself: then it can also delete its own file. Here somebody waits for its answer.
        A new name for each run: for some hundredths of a second after its end Windows can refuse to write over a program."""
        copy = self.log.parent / f"Un-{secrets.token_hex(4)}.exe"
        shutil.copyfile(self.program / "uninstall.exe", copy)
        line = f'"{copy}" /S {" ".join(options)} _?={self.program}'
        return subprocess.run(line, timeout=300, check=False, env={**self.environment(), **more}).returncode

    def forget(self) -> None:
        """After a test that failed, too: no entry of it stays in the account."""
        if (self.program / "uninstall.exe").is_file():
            self.uninstall()
        _remove_entries(self.app)

    def environment(self) -> dict[str, str]:
        return {**os.environ, "TEMP": str(self.log.parent), "TMP": str(self.log.parent)}

    def versions(self) -> set[str]:
        return {(self.program / name / "version.txt").read_text(encoding="ascii") for name in FOLDERS}

    def registered(self) -> bool:
        import winreg

        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{self.app}"))
        except FileNotFoundError:
            return False
        return True


@pytest.fixture(autouse=True)
def guard(tmp_path: Path) -> Iterator[None]:
    """No test of this file may lead to a window of Windows or of PADOS: the setup runs silently."""
    with windows_program.module("error_windows").ErrorWindowGuard(tmp_path.name + "\\"):
        yield


@pytest.fixture
def made(setups: dict[str, Path], tmp_path: Path) -> Iterator[Installation]:
    installation = Installation(setups, tmp_path)
    try:
        yield installation
    finally:
        installation.forget()


def test_the_entry_of_an_uninstaller_that_still_runs_is_not_taken_away(tmp_path: Path) -> None:
    """Its folder is gone already. Another group of these tests may begin at this very moment."""
    import winreg

    app, folder = f"PADOS-test-{secrets.token_hex(4)}", tmp_path / "gone"
    key = rf"{UNINSTALL}\{app}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as entry:
        winreg.SetValueEx(entry, "InstallLocation", 0, winreg.REG_SZ, str(folder))
    python = sys._base_executable  # type: ignore[attr-defined]  # not the start program of the virtual environment: it starts another one
    at_work = subprocess.Popen(f'"{python}" -I -c "import time; time.sleep(60)" /S _?={folder}')
    try:
        _remove_entries_without_a_program()
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, key))
        at_work.kill()
        at_work.wait()
        _remove_entries_without_a_program()
        with pytest.raises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, key)
    finally:
        at_work.kill()
        at_work.wait()
        _remove_entries(app)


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


def _shortcut(path: Path, target: Path | None = None) -> str:
    """The program that an entry starts. ``target``: makes the entry first. WScript.Shell works on a copy with a plain name: on an English
    Windows it cannot save a name with Chinese letters, and says nothing."""
    made = f"$l.TargetPath = '{target}'; $l.Save();" if target else ""
    path.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        plain = Path(folder) / "entry.lnk"
        if not target:
            shutil.copyfile(path, plain)
        command = f"$l = (New-Object -ComObject WScript.Shell).CreateShortcut('{plain}'); {made} [Console]::Out.Write($l.TargetPath)"
        found = subprocess.run([str(SYSTEM / "WindowsPowerShell" / "v1.0" / "powershell.exe"), "-NoProfile", "-Command", command],
                               check=True, capture_output=True, text=True).stdout
        if target:
            shutil.copyfile(plain, path)
    return found


OTHERS = "start another program|會啟動其他程式"


@pytest.mark.parametrize("option", ["", "/AUTOSTART=yes", "/AUTOSTART=no"])
@pytest.mark.parametrize("content", ["another program", "no entry at all"])
def test_an_entry_for_the_start_of_windows_that_is_not_of_pados_stays(made: Installation, content: str, option: str) -> None:
    if content == "another program":
        _shortcut(made.autostart, SYSTEM / "cmd.exe")
    else:
        made.autostart.write_bytes(b"mine")
    before = made.autostart.read_bytes()
    for version in ("1.0.0", "2.0.0"):
        assert made.install(version, None, option) == 0 and made.autostart.read_bytes() == before, made.reason(9)
        named = str(made.autostart) in made.reason(9)
        assert named == (option == "/AUTOSTART=yes" or content != "another program"), made.reason(9)
        assert not named or re.search(OTHERS, made.reason(9))
    assert made.uninstall() == 0 and made.autostart.read_bytes() == before


def test_an_entry_of_the_start_menu_that_starts_another_program_stays(made: Installation) -> None:
    entry = made.menu / "PADOS.lnk"
    _shortcut(entry, SYSTEM / "cmd.exe")
    before = entry.read_bytes()
    for version in ("1.0.0", "2.0.0"):
        assert made.install(version) == 0 and entry.read_bytes() == before, made.reason(9)
        assert str(entry) in made.reason(9) and re.search(OTHERS, made.reason(9)) and len(list(made.menu.iterdir())) == 6
    assert made.uninstall() == 0 and [path.name for path in made.menu.iterdir()] == ["PADOS.lnk"] and entry.read_bytes() == before


def test_entries_of_a_pados_that_is_not_there_any_more_are_written_again(made: Installation) -> None:
    """The person deleted its folder by hand. Without this the new one would have no entry."""
    gone = made.program.with_name("deleted by hand") / "PADOS.exe"
    for entry in (made.menu / "PADOS.lnk", made.autostart):
        assert Path(_shortcut(entry, gone)) == gone
    assert made.install("1.0.0") == 0 and not made.reason(), made.reason(9)
    for entry in (made.menu / "PADOS.lnk", made.autostart):
        assert os.path.samefile(_shortcut(entry), made.program / "PADOS.exe")
    assert made.install("2.0.0") == 0 and made.autostart.is_file() and not made.reason(), "an upgrade keeps the choice"
    assert made.install("2.0.0", None, "/AUTOSTART=no") == 0 and not made.autostart.exists()
    assert made.uninstall() == 0 and not made.menu.exists()


def test_an_entry_of_another_program_whose_uninstaller_is_gone_stays(made: Installation) -> None:
    """Many products have an uninstall.exe: its name alone does not make an entry one of PADOS."""
    gone = made.program.with_name("another product") / "uninstall.exe"
    entries = [made.menu / "PADOS.lnk", made.menu / "Uninstall PADOS.lnk", made.menu / "解除安裝 PADOS.lnk", made.autostart]
    before = {}
    for entry in entries:
        assert Path(_shortcut(entry, gone)) == gone
        before[entry] = entry.read_bytes()
    for version in ("1.0.0", "2.0.0"):
        assert made.install(version, None, "/AUTOSTART=yes") == 0, made.reason(9)
        assert {entry: entry.read_bytes() for entry in entries} == before and re.search(OTHERS, made.reason(9)), made.reason(9)
    assert made.uninstall() == 0 and {entry: entry.read_bytes() for entry in entries if entry.is_file()} == before


def test_the_uninstall_entry_of_a_pados_that_was_deleted_by_hand_is_written_again(made: Installation) -> None:
    """Windows still has the place where it was."""
    old = made.program.with_name("deleted by hand")
    assert made.install("1.0.0", old) == 0, made.reason()
    names = {path.name for path in made.menu.iterdir()}
    shutil.rmtree(old)
    assert made.install("2.0.0") == 0 and not made.reason(), made.reason(9)
    assert {path.name for path in made.menu.iterdir()} == names and len(names) == 6
    for entry in made.menu.iterdir():
        assert os.path.samefile(Path(_shortcut(entry)).parent, made.program), entry
    assert made.uninstall() == 0 and not made.menu.exists()


def test_a_folder_below_one_that_other_accounts_can_change_is_refused(made: Installation) -> None:
    shared = Path(os.environ.get("PUBLIC", "C:/Users/Public")) / f"{made.app} 驗收 ไทย"  # inherits rights of every account
    shared.mkdir()
    try:
        subprocess.run([str(SYSTEM / "icacls.exe"), str(shared), "/grant", "*S-1-5-32-545:(OI)(CI)M"], capture_output=True, check=True)
        assert made.install("1.0.0", shared / "PADOS") == 2
        assert f"{shared} can be changed by S-1-5-" in made.reason(20), "the log names the folder as it is written"
        assert made.install("1.0.0", shared / "missing" / "PADOS") == 2
        detour = Path(os.environ["USERPROFILE"]) / ".." / "Public" / shared.name / "PADOS"
        assert made.install("1.0.0", detour) == 2
        assert list(shared.iterdir()) == [] and not made.registered()
    finally:
        shared.rmdir()


def _sound(program: Path) -> bool:
    return windows_program.run(program / "pados-run.exe", "check").returncode == 0


def test_a_copy_that_differs_from_the_build_changes_nothing(made: Installation) -> None:
    assert made.install("3.0.0") == 2 and not (made.program / "package").exists()
    assert made.uninstall() == 0 and not made.registered()  # what stays is a folder new-..., and it stops nobody
    assert made.install("1.0.0") == 0 and _sound(made.program)
    assert made.install("3.0.0") == 2 and made.versions() == {"1.0.0"} and _sound(made.program)


def test_it_can_be_installed_again_right_after_it_was_uninstalled(made: Installation) -> None:
    for _ in range(4):
        assert made.install("1.0.0") == 0, made.reason()
        (made.program / windows_program.PYTHON / "part.dll").write_bytes(b"")
        assert made.uninstall() == 0
        assert not made.program.exists() or [path.name for path in made.program.iterdir()] == ["uninstall.exe"]
        assert made.install("1.0.0") == 0, made.reason()
        assert made.uninstall() == 0


def test_the_data_of_a_portable_program_is_never_touched(made: Installation) -> None:
    """A setup into the folder of the portable program, an upgrade, and an uninstallation with the deletion of the data."""
    data = made.program / "PADOS-Data" / "data" / "workspace" / "file.txt"
    data.parent.mkdir(parents=True)
    data.write_text("mine", encoding="ascii")
    assert made.install("1.0.0") == 2 and not made.registered(), "a folder with something of somebody is refused"
    (made.program / "PADOS-Data").rename(made.home.parent / "aside")
    assert made.install("1.0.0") == 0
    (made.home.parent / "aside").rename(made.program / "PADOS-Data")
    assert made.install("2.0.0") == 0, made.reason()
    assert data.read_text(encoding="ascii") == "mine"
    made.uninstall("/DELETEDATA=yes")
    assert data.read_text(encoding="ascii") == "mine" and not made.registered()


def test_a_folder_with_a_file_of_somebody_else_is_refused(made: Installation) -> None:
    for name in ("letter.txt", "new-letter.txt", "new-12345678"):
        made.program.mkdir()
        (made.program / name).write_text("x", encoding="ascii")
        assert made.install("1.0.0") == 2 and str(made.program) in made.reason()
        assert [path.name for path in made.program.iterdir()] == [name] and not made.registered()
        (made.program / name).unlink()
        made.program.rmdir()


@pytest.mark.parametrize("beside", [(), ("install.txt",), ("package.old/x.txt",)], ids=["alone", "with a list", "with an old folder"])
def test_the_uninstaller_of_another_program_is_not_written_over(made: Installation, beside: tuple[str, ...]) -> None:
    """The setup says so before it writes anything, also when the version information names another product."""
    for source in (None, Path(os.environ["SYSTEMROOT"]) / "System32" / "where.exe"):
        folder = made.program
        folder.mkdir()
        (folder / "uninstall.exe").write_bytes(source.read_bytes() if source else b"MZ of somebody else")
        for name in beside:
            (folder / name).parent.mkdir(exist_ok=True)
            (folder / name).write_text("mine", encoding="ascii")
        before = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
        assert made.install("1.0.0") == 2 and str(folder) in made.reason(), made.reason()
        assert {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()} == before and not made.registered()
        shutil.rmtree(folder)


@pytest.mark.parametrize("left", [
    ("uninstall.exe",), ("install.txt",), ("install.txt", "uninstall.exe"), ("cut install.txt", "uninstall.exe"), ("cut install.txt", "pados-files.txt"),
    ("install.txt", "broken uninstall.exe"),
], ids=" and ".join)
def test_what_is_left_of_pados_is_repaired_without_an_entry_in_windows(made: Installation, left: tuple[str, ...]) -> None:
    assert made.install("1.0.0") == 0
    for path in list(made.program.iterdir()):
        if path.is_dir():
            shutil.rmtree(path)
        elif path.name not in {name.split()[-1] for name in left}:
            path.unlink()
    for name in left:
        if name.startswith(("cut", "broken")):
            (made.program / name.split()[-1]).write_bytes(b"MZ" if name.startswith("broken") else b"")
    _remove_entries(made.app)
    assert made.install("2.0.0") == 0, made.reason()
    assert _sound(made.program) and made.versions() == {"2.0.0"} and made.registered()


def test_a_foreign_library_does_not_survive_an_upgrade_in_a_place_where_it_is_loaded(made: Installation) -> None:
    assert made.install("1.0.0") == 0
    beside_python, beside_pados = made.program / windows_program.PYTHON / "version.dll", made.program / "version.dll"
    for path in (beside_python, beside_pados):
        path.write_bytes(b"foreign")
        assert not _sound(made.program)
    assert made.install("2.0.0") == 0 and _sound(made.program)
    assert not beside_python.exists() and not beside_pados.exists()
    assert (made.program / "version.dll.not-of-pados").read_bytes() == b"foreign"
    (made.program / "version.dll.not-of-pados").unlink()


def test_a_setup_that_is_killed_while_it_copies_leaves_the_version_before(made: Installation) -> None:
    assert made.install("1.0.0") == 0
    line = f'"{made.setups["2.0.0"]}" /S /APPID={made.app} /HOME={made.home} /D={made.program}'
    for _ in range(5):
        running = subprocess.Popen(line)
        while running.poll() is None and not list(made.program.glob("new-*")):
            time.sleep(0.001)
        running.kill()
        running.wait()
        done = made.versions() == {"2.0.0"}
        assert done or (made.versions() == {"1.0.0"} and _sound(made.program))
        if done:
            break
    assert made.install("2.0.0") == 0 and made.versions() == {"2.0.0"} and _sound(made.program)
    assert not list(made.program.glob("new-*"))


def test_a_second_setup_on_the_same_folder_is_refused(made: Installation) -> None:
    assert made.install("1.0.0") == 0
    with windows_program.module("exclusive_file").held(made.program / "setup.lock"):
        assert made.install("2.0.0") == 2 and made.uninstall() == 2
    assert made.versions() == {"1.0.0"} and _sound(made.program)
    lines = [f'"{made.setups[version]}" /S /APPID={made.app} /HOME={made.home} /D={made.program}' for version in ("2.0.0", "2.0.0", "2.0.0")]
    codes = [process.wait(300) for process in [subprocess.Popen(line) for line in lines]]
    assert set(codes) <= {0, 2} and 0 in codes, codes
    assert made.versions() == {"2.0.0"} and _sound(made.program)


def test_the_files_beside_the_folders_go_back_too(made: Installation) -> None:
    assert made.install("1.0.0") == 0
    held = (made.program / "postgres" / "version.txt").open("rb")
    try:
        assert made.install("2.0.0") == 2
    finally:
        held.close()
    assert made.versions() == {"1.0.0"} and _sound(made.program), "list, start programs and folders are of one version"


@pytest.mark.parametrize("name", ["plain", "with some blanks", "中文 資料夾", "limit", "over the limit"])
def test_folders_that_work_and_the_one_that_is_refused(made: Installation, name: str) -> None:
    if name.endswith("limit"):
        allowed = windows_program.module("file_list").WINDOWS_MAX_PATH - len("\\new-00000000") - 1 - len("package/runtime/python/pythonw.exe")
        name = "x" * (allowed - len(str(made.program.parent)) - 1 + (name != "limit"))
    made.program = made.program.parent / name
    refused = len(name) > 100 and len(str(made.program)) > 259 - 13 - 1 - len("package/runtime/python/pythonw.exe")
    assert made.install("1.0.0") == (2 if refused else 0)
    assert made.program.exists() is not refused and (refused or _sound(made.program))


def test_a_data_folder_with_too_long_a_path_is_refused_before_anything_is_copied(made: Installation) -> None:
    made.home = made.home.parent / ("h" * 230)
    assert made.install("1.0.0") == 2 and not made.program.exists() and not made.registered()
    assert made.reason().endswith("h" * 230), "the path that is too long, not the size of a leftover"


def test_the_reason_names_the_long_path_also_when_there_are_leftovers(made: Installation) -> None:
    assert made.install("1.0.0") == 0 and made.uninstall() == 0
    (made.program / "old-0a1b2c3d" / "package").mkdir(parents=True)
    made.home = made.home.parent / ("h" * 230)
    assert made.install("1.0.0") == 2 and made.reason().endswith("h" * 230), made.reason(5)
