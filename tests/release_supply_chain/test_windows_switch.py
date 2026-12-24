# SPDX-License-Identifier: AGPL-3.0-only
"""The change of the folders (launcher/switch.c), killed or held at every single step, with and without what an earlier switch left.
Afterwards the version before or the new one is whole, and the start program itself says so."""
from __future__ import annotations

import os
import shutil
import subprocess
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
        shutil.rmtree(root)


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
