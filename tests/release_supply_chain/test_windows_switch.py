# SPDX-License-Identifier: AGPL-3.0-only
"""The change of the folders (launcher/switch.c), killed or held at every single step, with and without what an earlier switch left.
Afterwards the version before or the new one is whole, and the start program itself says so."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.release_supply_chain import windows_program as made

pytestmark = pytest.mark.skipif(not made.can_build(), reason="needs Windows and the Visual C++ build tools")
NEW = "new-0a1b2c3d"
KILL = """static void step(void) {
    static int count;
    char text[16] = "0";
    GetEnvironmentVariableA("KILL_AT", text, sizeof text);
    if (++count == atoi(text)) TerminateProcess(GetCurrentProcess(), 99);
}
#define STEP() step()"""


@pytest.fixture(scope="module")
def versions(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("switch")
    stand_in = made.compile_stand_in(folder / "stand-in")
    return {version: made.make_stage(folder / version, stand_in, version) for version in ("1.0.0", "2.0.0")}


@pytest.fixture(scope="module")
def killer(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The start program with a kill after the step KILL_AT; everything else is as in the real one."""
    folder, builder = tmp_path_factory.mktemp("killer"), made.module("build_launcher")
    source = Path(shutil.copytree(builder.SOURCE, folder / "source"))
    code, place = (source / "switch.c").read_text(encoding="utf-8"), "#define STEP() ((void)0) /* a test puts a kill here */"
    assert code.count(place) == 1
    (source / "switch.c").write_text(code.replace(place, KILL), encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(builder, "SOURCE", source)
        return Path(builder.build(folder / "door")) / "pados-run.exe"


@pytest.fixture(autouse=True)
def guard(tmp_path: Path) -> Iterator[None]:
    with made.module("error_windows").ErrorWindowGuard(tmp_path.name + "\\"):
        yield


def _prepare(versions: dict[str, Path], root: Path, *, leftovers: bool) -> Path:
    shutil.copytree(versions["1.0.0"], root)
    shutil.copytree(versions["2.0.0"], root / NEW)
    if leftovers:  # an earlier, finished switch could not delete them completely
        for name in made.FOLDERS:
            (root / f"{name}.old").mkdir()
            (root / f"{name}.old" / "version.txt").write_text("stale", encoding="ascii")
        (root / "PADOS.exe.old").write_bytes(b"stale")
    return root


def _version(root: Path) -> str:
    """The version of every part, after the program itself found the folder whole."""
    done = made.run(root / "PADOS.exe", "check", "--quiet")
    assert done.returncode == 0, (root / "pados-start.log").read_text(encoding="utf-8")
    found = {(root / name / "version.txt").read_text(encoding="ascii") for name in made.FOLDERS}
    assert len(found) == 1, found
    assert made.run(root / "pados-run.exe", "stop").returncode == 7, "and it starts"
    return found.pop()


@pytest.mark.parametrize("leftovers", [False, True], ids=["clean", "leftovers"])
def test_a_kill_at_every_step_leaves_a_version_that_starts(versions: dict[str, Path], killer: Path, tmp_path: Path, leftovers: bool) -> None:
    for step in range(1, 200):
        root = _prepare(versions, tmp_path / f"at{step}", leftovers=leftovers)
        code = made.run(killer, "--root", str(root), "switch", NEW, KILL_AT=str(step)).returncode
        assert (root / "PADOS.exe").is_file(), "the entries of the Start menu find it at every moment"
        if code == 0:
            break
        assert code == 99
        assert _version(root) == "1.0.0", step
        old = {path.read_bytes() for path in root.rglob("*") if ".old" in str(path.relative_to(root)) and path.is_file()}
        assert not (root / "setup.pending").exists() and old <= {b"stale"}, step
        assert made.run(killer, "--root", str(root), "switch", NEW).returncode == 0, "the same copy is good for the next try"
        assert _version_after_commit(root) == "2.0.0"
        shutil.rmtree(root)
    assert step > 15 and _version_after_commit(root) == "2.0.0"


def _version_after_commit(root: Path) -> str:
    (root / "setup.pending").unlink()  # the setup does this when everything else is written
    return _version(root)


@pytest.mark.parametrize("leftovers", [False, True], ids=["clean", "leftovers"])
def test_a_kill_of_the_way_back_is_undone_too(versions: dict[str, Path], killer: Path, tmp_path: Path, leftovers: bool) -> None:
    for step in range(1, 200):
        root = _prepare(versions, tmp_path / f"at{step}", leftovers=leftovers)
        assert made.run(killer, "--root", str(root), "switch", NEW).returncode == 0
        code = made.run(killer, "--root", str(root), "undo", KILL_AT=str(step)).returncode
        assert _version(root) == "1.0.0", step
        shutil.rmtree(root)
        if code == 0:
            break
    assert step > 10


def _parts(root: Path) -> list[str]:
    return [path.name for path in root.iterdir() if not path.name.startswith("new-") and path.suffix != ".old"]


def _clean(root: Path) -> None:
    """Only to save room. A virus scanner can hold a file for a moment; a program of the test that still runs is a fault."""
    try:
        shutil.rmtree(root)
    except PermissionError:
        assert made.module("processes").names_below(f"{root}\\") == [], "a program of the test still runs"
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize("leftovers", [False, True], ids=["clean", "leftovers"])
@pytest.mark.parametrize("side", ["old", "new"])
def test_a_file_that_is_held_at_any_step_leaves_the_version_before(versions: dict[str, Path], tmp_path: Path, side: str, leftovers: bool,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    builder = made.module("build_launcher")
    source = Path(shutil.copytree(builder.SOURCE, tmp_path / "source"))
    code = (source / "switch.c").read_text(encoding="utf-8")
    assert "#define TRIES 20" in code
    (source / "switch.c").write_text(code.replace("#define TRIES 20", "#define TRIES 1"), encoding="utf-8")  # without the patience
    monkeypatch.setattr(builder, "SOURCE", source)
    door = builder.build(tmp_path / "door") / "pados-run.exe"
    for name in _parts(versions["1.0.0"]):
        root = _prepare(versions, tmp_path / f"held-{name}", leftovers=leftovers)
        part = (root if side == "old" else root / NEW) / name
        with (part / "version.txt" if part.is_dir() else part).open("rb"):
            assert made.run(door, "--root", str(root), "switch", NEW).returncode == 46, name
        assert _version(root) == "1.0.0", name
        _clean(root)


def test_the_new_version_is_checked_in_its_place(versions: dict[str, Path], tmp_path: Path) -> None:
    root = _prepare(versions, tmp_path / "program", leftovers=False)
    (root / NEW / "cli" / "version.txt").write_text("2.0.1", encoding="ascii")
    door = versions["1.0.0"] / "pados-run.exe"
    assert made.run(door, "--root", str(root), "switch", NEW).returncode == 46 and _version(root) == "1.0.0"


def test_each_foreign_library_beside_the_program_gets_a_name_of_its_own(versions: dict[str, Path], tmp_path: Path) -> None:
    root = _prepare(versions, tmp_path / "program", leftovers=False)
    (root / "version.dll").write_bytes(b"second")
    (root / "version.dll.not-of-pados").write_bytes(b"first")
    assert made.run(versions["1.0.0"] / "pados-run.exe", "--root", str(root), "switch", NEW).returncode == 0
    assert _version_after_commit(root) == "2.0.0"
    assert (root / "version.dll.not-of-pados").read_bytes() == b"first" and (root / "version.dll.not-of-pados-2").read_bytes() == b"second"


def test_links_go_and_what_they_point_to_stays(versions: dict[str, Path], tmp_path: Path) -> None:
    root, person = _prepare(versions, tmp_path / "program", leftovers=True), tmp_path / "person"
    person.mkdir()
    (person / "keep.txt").write_text("mine", encoding="ascii")
    places = [root / "package.old" / "link", root / "node" / "deep" / "link", root / "postgres.old"]
    (root / "node" / "deep").mkdir()
    shutil.rmtree(root / "postgres.old")
    for place in places:
        subprocess.run([str(made.WINDOWS / "System32" / "cmd.exe"), "/c", "mklink", "/J", str(place), str(person)], check=True, capture_output=True)
    assert made.run(versions["1.0.0"] / "pados-run.exe", "--root", str(root), "links").returncode == 0
    assert not [place for place in places if os.path.lexists(place)]
    assert (person / "keep.txt").read_text(encoding="ascii") == "mine" and (root / "node" / "node.exe").is_file()


def test_only_the_setup_changes_folders(versions: dict[str, Path], tmp_path: Path) -> None:
    root = _prepare(versions, tmp_path / "program", leftovers=False)
    for words in (("switch", NEW), ("undo",), ("links",), ("--root", str(root), "switch")):
        assert made.run(root / "pados-run.exe", *words).returncode == 45


def test_a_list_of_names_that_leads_out_of_the_folder_moves_nothing(versions: dict[str, Path], tmp_path: Path) -> None:
    root, outside = _prepare(versions, tmp_path / "program", leftovers=False), tmp_path / "outside.old"
    outside.mkdir()
    (root / "setup.pending").write_text(f"pados-switch 1\n{NEW}\n+..\\outside\nend\n", encoding="ascii")
    assert made.run(versions["1.0.0"] / "pados-run.exe", "--root", str(root), "undo").returncode == 0
    assert outside.is_dir() and not (tmp_path / "outside").exists() and _version(root) == "1.0.0"


def _waits_for(path: Path) -> None:
    for _ in range(400):
        if path.exists():
            return
        time.sleep(0.05)
    raise AssertionError(path)


@pytest.mark.parametrize("held", ["package", "postgres"])
def test_a_start_waits_for_a_switch_that_outlived_its_setup(versions: dict[str, Path], tmp_path: Path, held: str) -> None:
    """Without that it undid what the switch did at the same time: a mixture of two versions, and no setup.pending any more."""
    root = _prepare(versions, tmp_path / "program", leftovers=False)
    with (root / held / "version.txt").open("rb"):
        moving = subprocess.Popen([str(versions["1.0.0"] / "pados-run.exe"), "--root", str(root), "switch", NEW], env=made.CLEAN)
        _waits_for(root / "setup.pending")
        starts = [subprocess.Popen([str(root / "PADOS.exe"), "check", "--quiet"], env=made.CLEAN) for _ in range(2)]
        time.sleep(2)
    codes = [moving.wait(120), *(start.wait(120) for start in starts)]
    assert codes[0] == 0 and set(codes[1:]) <= {0, 43}, codes
    assert _version(root) == "1.0.0" and not (root / "setup.pending").exists() and not (root / "setup.switch").exists()


def test_who_does_not_get_the_folders_changes_nothing(versions: dict[str, Path], tmp_path: Path) -> None:
    root, report = _prepare(versions, tmp_path / "program", leftovers=False), tmp_path / "report.txt"
    (root / "setup.pending").write_text(f"pados-switch 1\n{NEW}\n+node\nend\n", encoding="ascii")
    before = sorted(str(path) for path in root.rglob("*"))
    door = str(versions["1.0.0"] / "pados-run.exe")
    with made.module("exclusive_file").held(root / "setup.switch"):
        lines = [[door, "--root", str(root), "--report", str(report), "switch", NEW], [door, "--root", str(root), "undo"],
                 [door, "--root", str(root), "links"], [str(root / "pados-run.exe"), "check"]]
        assert [process.wait(90) for process in [subprocess.Popen(line, env=made.CLEAN) for line in lines]] == [43] * 4
    after = sorted(str(path) for path in root.rglob("*") if path.name not in {"setup.switch", "pados-start.log"})
    assert after == before and "setup.switch" in report.read_text(encoding="utf-16")


def test_a_read_only_lock_of_a_computer_that_was_switched_off_is_no_obstacle(versions: dict[str, Path], tmp_path: Path) -> None:
    root = _prepare(versions, tmp_path / "program", leftovers=False)
    for name in ("setup.switch", "setup.lock"):
        (root / name).touch()
        (root / name).chmod(stat.S_IREAD)
    (root / "setup.pending").write_text(f"pados-switch 1\n{NEW}\n+node\nend\n", encoding="ascii")
    started = time.monotonic()
    assert made.run(root / "pados-run.exe", "check").returncode == 0 and time.monotonic() - started < 20
    assert not [name for name in ("setup.switch", "setup.lock", "setup.pending") if (root / name).exists()]


@pytest.mark.parametrize("pending", [False, True])
def test_a_folder_in_the_place_of_the_lock_is_named_at_once(versions: dict[str, Path], tmp_path: Path, pending: bool) -> None:
    """Nobody can have it open as the lock. So nothing is in motion, and only what must move folders is refused."""
    root, report = _prepare(versions, tmp_path / "program", leftovers=False), tmp_path / "report.txt"
    (root / "setup.switch").mkdir()
    if pending:
        (root / "setup.pending").write_text(f"pados-switch 1\n{NEW}\n+node\nend\n", encoding="ascii")
    started = time.monotonic()
    check = made.run(root / "pados-run.exe", "check", "--json")
    stop = made.run(root / "pados-run.exe", "stop")
    undo = made.run(versions["1.0.0"] / "pados-run.exe", "--root", str(root), "--report", str(report), "undo")
    assert time.monotonic() - started < 20 and undo.returncode == 43 and "setup.switch" in report.read_text(encoding="utf-16")
    if pending:
        assert check.returncode == 43 and json.loads(check.stdout)["file"] == "setup.switch"
        assert stop.returncode == 43 and "setup.switch" in stop.stderr.decode("utf-8")
    else:
        assert check.returncode == 0 and stop.returncode == 7  # the stand-in for Python answered


def test_pados_is_stopped_also_when_somebody_holds_the_lock(versions: dict[str, Path], tmp_path: Path) -> None:
    root = _prepare(versions, tmp_path / "program", leftovers=False)
    node = root / "node" / "node.exe"
    shutil.copyfile(made.WINDOWS / "System32" / "PING.EXE", node)
    running = subprocess.Popen([str(node), "-n", "200", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        with made.module("exclusive_file").held(root / "setup.switch"):
            done = made.run(root / "pados-run.exe", "stop", seconds=90)
        said = done.stderr.decode("utf-8")
        assert done.returncode == 43 and "setup.switch" in said and running.poll() is not None
    finally:
        running.kill()
        running.wait()


def test_an_exchange_that_cannot_be_taken_back_is_damage_and_pados_can_be_stopped(versions: dict[str, Path], tmp_path: Path) -> None:
    """No setup works any more. "A setup is at work" would be said for ever, and PADOS could not be stopped."""
    root = _prepare(versions, tmp_path / "program", leftovers=False)
    node = root / "node" / "node.exe"
    shutil.copyfile(made.WINDOWS / "System32" / "PING.EXE", node)
    (root / "setup.pending").write_text(f"pados-switch 1\n{NEW}\n+package\nend\n", encoding="ascii")
    os.replace(root / "package", root / "package.old")
    running = subprocess.Popen([str(node), "-n", "600", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        with (root / "package.old" / "version.txt").open("rb"):
            check = made.run(root / "pados-run.exe", "check", "--json", seconds=120)
            assert check.returncode == 40 and json.loads(check.stdout)["code"] != "SETUP_IS_AT_WORK", check.stdout
            stop = made.run(root / "pados-run.exe", "stop", seconds=120)
        assert stop.returncode != 43 and running.poll() is not None, stop.stderr
        assert (root / "setup.pending").exists(), "the next start or setup takes it back"
    finally:
        running.kill()
        running.wait()
    shutil.copyfile(versions["1.0.0"] / "node" / "node.exe", node) if (versions["1.0.0"] / "node" / "node.exe").exists() else node.unlink()
    assert _version(root) == "1.0.0" and not (root / "setup.pending").exists()


def test_a_start_that_saw_a_setup_come_and_go_reports_no_damage(versions: dict[str, Path], tmp_path: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """The setup began when the start already compared the files, and was ended in the middle of its work."""
    root, builder = _prepare(versions, tmp_path / "program", leftovers=False), made.module("build_launcher")
    source, place = Path(shutil.copytree(builder.SOURCE, tmp_path / "source")), "    Work *work = argument;\n"
    code = (source / "check.c").read_text(encoding="utf-8")
    assert code.count(place) == 1
    (source / "check.c").write_text(code.replace(place, f"{place}    Sleep(3000);\n"), encoding="utf-8")  # a look takes a while
    monkeypatch.setattr(builder, "SOURCE", source)
    slow = builder.build(tmp_path / "door")
    monkeypatch.setattr(builder, "current", lambda: slow)
    made.module("build_installer").seal(root)
    start = subprocess.Popen([str(root / "pados-run.exe"), "check", "--json"], env=made.CLEAN, stdout=subprocess.PIPE)
    time.sleep(1)
    assert start.poll() is None
    (root / "setup.pending").write_text(f"pados-switch 1\n{NEW}\n+postgres\n+package\nend\n", encoding="ascii")
    for name in ("package", "postgres"):
        os.replace(root / name, root / f"{name}.old")
    said = start.communicate(timeout=120)[0]
    assert start.returncode == 0, said
    assert not (root / "setup.pending").exists() and (root / "package").is_dir()


def test_a_switch_whose_setup_has_ended_does_not_begin(versions: dict[str, Path], tmp_path: Path) -> None:
    """The next setup may have looked for it already, and may be at work."""
    root, report = _prepare(versions, tmp_path / "program", leftovers=False), tmp_path / "report.txt"
    line = [str(versions["1.0.0"] / "pados-run.exe"), "--root", str(root), "--report", str(report), "switch", NEW]
    with made.module("exclusive_file").held(root / "setup.switch"):
        subprocess.run([sys.executable, "-c", "import subprocess, sys; subprocess.Popen(sys.argv[1:]); import time; time.sleep(1)", *line], check=True)
    _waits_for(report)
    assert _version(root) == "1.0.0" and (root / NEW / "cli").is_dir() and not (root / "setup.pending").exists()


def test_a_kill_on_a_disk_without_hard_links_is_repaired_by_the_setup(versions: dict[str, Path], tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """There (FAT32, exFAT) PADOS.exe is away for a moment. A kill then leaves nothing that the Start menu could start; the setup can."""
    builder = made.module("build_launcher")
    source = Path(shutil.copytree(builder.SOURCE, tmp_path / "source"))
    code = (source / "switch.c").read_text(encoding="utf-8")
    for old, new in (("CreateHardLinkW(aside, place, NULL)", "FALSE"), ("#define STEP() ((void)0) /* a test puts a kill here */", KILL)):
        assert code.count(old) == 1
        code = code.replace(old, new)
    (source / "switch.c").write_text(code, encoding="utf-8")
    monkeypatch.setattr(builder, "SOURCE", source)
    door, away = builder.build(tmp_path / "door") / "pados-run.exe", 0
    for step in range(1, 200):
        root = _prepare(versions, tmp_path / f"at{step}", leftovers=False)
        if made.run(door, "--root", str(root), "switch", NEW, KILL_AT=str(step)).returncode == 0:
            break
        away += not (root / "PADOS.exe").exists()
        assert made.run(door, "--root", str(root), "undo").returncode == 0  # as the setup does with its own copy
        assert _version(root) == "1.0.0", step
        shutil.rmtree(root)
    assert step > 15 and away == 1


def test_a_link_in_an_unfinished_copy_goes_and_nothing_else(versions: dict[str, Path], tmp_path: Path) -> None:
    root, person = _prepare(versions, tmp_path / "program", leftovers=False), tmp_path / "person"
    person.mkdir()
    (person / "keep.txt").write_text("mine", encoding="ascii")
    places = [root / NEW / "node" / "link", root / "cli" / "link"]
    for place in places:
        subprocess.run([str(made.WINDOWS / "System32" / "cmd.exe"), "/c", "mklink", "/J", str(place), str(person)], check=True, capture_output=True)
    assert made.run(versions["1.0.0"] / "pados-run.exe", "--root", str(root), "links", NEW).returncode == 0
    assert not os.path.lexists(places[0]) and os.path.lexists(places[1]) and (person / "keep.txt").is_file()
