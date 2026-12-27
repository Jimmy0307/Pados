# SPDX-License-Identifier: AGPL-3.0-only
"""What the launcher never does to data: replace it, delete what PADOS did not make, or stop work on it."""
from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from pados.connectivity.storage import store_lock
from pados.enterprise import key_store
from pados.enterprise.key_store import DATABASE, InstallationSecrets, KeyStore, KeyStoreError
from pados.enterprise.secrets import SecretValue
from pados.install import desktop, desktop_data, home_marker, lifecycle_lock
from pados.install.desktop import DesktopError, Program
from pados.install.home import config_file, ensure_layout
from tests.install.memory_keys import MemoryKeys, use_memory
from tests.windows_links import create_link_or_skip

UP = {"endpoint": "http://127.0.0.1:8088"}
ADDRESS = desktop.Address.of(UP)
YES = argparse.Namespace(yes=True)
SOURCE = Path(__file__).resolve().parents[2] / "src"


class Scripted(Program):
    """Answers from a list per command; an answer that is an error is raised."""

    def pados(self, home: Path, *arguments: str) -> dict[str, Any]:
        CALLS.append(arguments)
        waiting = ANSWERS.get(arguments[0], [{}])
        answer = waiting.pop(0) if len(waiting) > 1 else waiting[0]
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)


CALLS: list[tuple[str, ...]] = []
ANSWERS: dict[str, list[Any]] = {}


def _program(folder: Path, home: Path) -> Scripted:
    (folder / "cli" / "bin").mkdir(parents=True)
    (folder / "cli" / "bin" / "pados.js").touch()
    (folder / "install.txt").write_text(f"home={home}\n", encoding="utf-16")
    return Scripted(folder)


@pytest.fixture
def program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Scripted:
    CALLS.clear()
    ANSWERS.clear()
    use_memory(monkeypatch)
    return _program(tmp_path / "program", tmp_path / "home")


def _made(home: Path) -> Path:
    home_marker.claim(home)
    (home / home_marker.UNFINISHED).unlink()  # PADOS ran here
    ensure_layout(home)
    config_file(home).write_text("PADOS_API_PORT=8088\nPADOS_CONTROL_TOKEN_SHA256=x\n", encoding="utf-8")
    return home


def _start(program: Program, answer: bool = False) -> tuple[str, str | None]:
    return desktop.start(program, program.home(), lambda _: answer)


def test_a_missing_database_is_not_replaced_by_an_empty_one(program: Scripted) -> None:
    home = _made(program.home())
    ANSWERS["up"] = [DesktopError("DATABASE_MISSING")]
    with pytest.raises(DesktopError, match="DATABASE_MISSING"):
        _start(program, answer=True)
    assert [call[0] for call in CALLS] == ["up"]
    (home / home_marker.UNFINISHED).touch()
    ANSWERS["up"] = [DesktopError("DATABASE_MISSING"), UP]
    assert _start(program)[0] == ADDRESS and "init" in [call[0] for call in CALLS]


def test_older_data_is_migrated_with_a_backup_after_a_yes(program: Scripted) -> None:
    _made(program.home())
    ANSWERS["up"] = [DesktopError("MIGRATIONS_PENDING")]
    with pytest.raises(DesktopError, match="MIGRATIONS_PENDING"):
        _start(program)
    assert [call[0] for call in CALLS] == ["up"]
    ANSWERS["up"] = [DesktopError("MIGRATIONS_PENDING"), {**UP, "recovered": "UPDATE_TAKEN_BACK"}]
    assert _start(program, answer=True) == (ADDRESS, "UPDATE_INTERRUPTED")
    assert ("update", "--migrate") in CALLS


def test_stop_waits_for_a_start_or_an_update_and_then_refuses(program: Scripted, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _made(program.home())
    monkeypatch.setattr(desktop, "_STOP_SECONDS", 0.2)
    with store_lock(home / "state" / "desktop"), pytest.raises(DesktopError, match="PADOS_BUSY"):
        desktop.cmd_stop(program, YES)
    assert CALLS == []
    ANSWERS["down"] = [DesktopError("DATABASE_WORK_RUNS")]
    with pytest.raises(DesktopError, match="DATABASE_WORK_RUNS"):
        desktop.cmd_stop(program, YES)
    assert CALLS == [("down", "--unless-in-use")], "it refuses while PADOS runs on"
    ANSWERS["down"] = [{"status": "NOT_RUNNING", "database": "IN_USE"}]
    with pytest.raises(DesktopError, match="DATABASE_IN_USE"):
        desktop.cmd_stop(program, YES)


def test_the_first_setup_refuses_a_folder_with_files_of_somebody(program: Scripted) -> None:
    home = program.home()
    home.mkdir()
    (home / "mine.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(home_marker.HomeNotEmpty):
        desktop.bring_up(program, home, lambda _: None, lambda _: False)
    assert [path.name for path in home.iterdir()] == ["mine.txt"] and CALLS == []
    assert desktop.cmd_stop(program, YES)["status"] == "NOT_SET_UP"
    assert desktop.cmd_delete_data(program, YES)["code"] == "NOT_A_PADOS_HOME"
    assert (home / "mine.txt").is_file()


def test_deletion_removes_only_what_pados_makes(program: Scripted) -> None:
    home = _made(program.home())
    mine = [home / "notes.txt", *(home / name / "mine.txt" for name in ("data", "logs", "backups", "config", "photos"))]
    ours = [home / "data" / "artifacts" / "a", home / "logs" / "api-20260101000000.log", home / "state" / "services.old",
            home / "backups" / "before-update-20260101000000-from-1" / "a.dump", home / "data" / "local" / "extensions" / "x.json"]
    for path in (*mine, *ours):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    result = desktop.cmd_delete_data(program, YES)
    assert result["status"] == "DELETED_WITH_REST" and sorted(result["left"]) == sorted(
        ["notes.txt", "photos", "data/mine.txt", "logs/mine.txt", "backups/mine.txt", "config/mine.txt"])
    assert all(path.is_file() for path in mine) and not any(path.exists() for path in ours)
    assert not config_file(home).exists() and home_marker.read(home) is not None
    for path in mine:
        path.unlink()
    (home / "photos").rmdir()
    assert desktop_data.delete(home) == [] and not home.exists()


def _own_folders() -> list[str]:
    """The name in each call of ``own_folder``. It must be written there: a name that is made elsewhere could not be found here."""
    found = set()
    for path in SOURCE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "own_folder" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.alias) and node.name.endswith("own_folder"):
                assert node.asname is None, f"{path.name}: use the name own_folder"
            if isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] == "own_folder":
                assert node.args and isinstance(node.args[0], ast.Constant), f"{path.name}:{node.lineno}: write the name in the call"
                found.add(str(node.args[0].value))
    return sorted(found)


def _folders_beside() -> list[str]:
    """What is made next to such a folder: ``runs.parent / "factory-drafts"``."""
    found = set()
    for path in SOURCE.rglob("*.py"):
        found |= set(re.findall(r"""\.parent / "(factory-[a-z-]+)\"""", path.read_text(encoding="utf-8")))
    return sorted(found)


@pytest.mark.parametrize("name", [*_own_folders(), *_folders_beside()])
def test_every_folder_that_a_part_of_pados_makes_for_itself_goes_with_the_data(program: Scripted, name: str) -> None:
    """A new one is added to ``desktop_data``: else its records stay after a deletion, and nobody names it when it is closed."""
    home = _made(program.home())
    record = home / name / "20260101-00000000" / "objects" / "record"
    record.parent.mkdir(parents=True)
    record.write_text("of a project", encoding="utf-8")
    record.chmod(0o444)  # as Git does
    assert desktop_data._is_ours(home / name, home)
    assert desktop.cmd_delete_data(program, YES) == {"status": "DELETED", "left": []} and not home.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="elsewhere a read-only file is deleted without a change of it")
def test_a_read_only_file_that_the_owner_has_too_keeps_its_mark(program: Scripted, tmp_path: Path) -> None:
    home = _made(program.home())
    theirs, ours = tmp_path / "repository of the owner" / "object", home / "factory" / "copy" / "object"
    for path in (theirs, ours):
        path.parent.mkdir(parents=True)
    theirs.write_text("x", encoding="utf-8")
    theirs.chmod(0o444)
    os.link(theirs, ours)  # as "git clone" from a folder of the same disk does
    assert desktop.cmd_delete_data(program, YES) == {"status": "DELETED", "left": []} and not home.exists()
    assert theirs.read_text(encoding="utf-8") == "x" and not theirs.stat().st_mode & 0o200


def test_the_folders_of_the_factory_and_the_checks_are_among_them() -> None:
    assert {"factory", "project-checks", "language-servers", "exclusive-inference"} <= set(_own_folders())
    assert _folders_beside() == ["factory-drafts", "factory-toolchains", "factory-work"]


@pytest.mark.skipif(os.name != "nt", reason="a junction is a Windows link")
def test_a_link_is_removed_and_its_target_stays(program: Scripted, tmp_path: Path) -> None:
    home, outside = _made(program.home()), tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").touch()
    for link in (home / "data" / "artifacts", home / "logs"):
        if link.exists():
            link.rmdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, check=True)
    desktop_data.delete(home)
    assert (outside / "keep.txt").is_file() and not (home / "logs").exists()


def test_the_settings_behind_a_link_are_not_deleted(program: Scripted, tmp_path: Path) -> None:
    """``config`` leads to a folder of the person with a file of the same name. The deletion of the settings comes before all others."""
    home, outside = _made(program.home()), tmp_path / "outside"
    outside.mkdir()
    for name in ("pados.env", "control.token", "key-names.json"):
        (outside / name).write_text("mine", encoding="ascii")
    config_file(home).unlink()
    for path in (home / "config").iterdir():
        path.unlink()
    (home / "config").rmdir()
    create_link_or_skip(outside, home / "config", directory=True)
    InstallationSecrets(home).set(DATABASE, "a password")
    assert desktop_data.delete(home) == [] and not home.exists()
    assert [path.read_text(encoding="ascii") for path in outside.iterdir()] == ["mine"] * 3
    assert InstallationSecrets(home).get(DATABASE) is None


def test_a_deletion_that_ends_early_leaves_no_way_back_to_the_settings(program: Scripted, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also behind a link: PADOS must never start with data that is half deleted."""
    home, outside = _made(program.home()), tmp_path / "outside"
    (home / "config").rename(outside)
    create_link_or_skip(outside, home / "config", directory=True)

    def refused(_: Path) -> None:
        raise PermissionError(13, "in use", str(home / "data"))

    monkeypatch.setattr(desktop_data, "forget_keys", refused)
    with pytest.raises(desktop_data.PartlyDeleted):
        desktop_data.delete(home)
    assert not config_file(home).exists() and (outside / "pados.env").is_file()


def test_a_folder_that_cannot_be_reached_is_not_called_deleted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_memory(monkeypatch)
    away = _program(tmp_path / "first", tmp_path / "disk" / "home")
    InstallationSecrets(away.home()).set(DATABASE, "a password")
    assert desktop.cmd_delete_data(away, YES) == {"status": "NOT_REACHABLE", "home": str(away.home())}
    assert InstallationSecrets(away.home()).get(DATABASE), "a disk that comes back finds its password"
    if os.name == "nt":
        letter = next(f"{item}:" for item in "QXYZWVU" if not Path(f"{item}:/").exists())
        assert not desktop_data.reachable(Path(f"{letter}/PADOS")) and not desktop_data.reachable(Path(r"\\localhost\no-such-share\PADOS"))
    near = _program(tmp_path / "second", tmp_path / "home")
    near.home().mkdir()
    InstallationSecrets(near.home()).set(DATABASE, "a password")
    assert desktop.cmd_delete_data(near, YES)["status"] == "DELETED"
    assert InstallationSecrets(near.home()).get(DATABASE) is None, "an empty folder: the keys go"
    assert InstallationSecrets(away.home()).get(DATABASE), "and those of another installation stay"
    near.home().rmdir()
    InstallationSecrets(near.home()).set(DATABASE, "a password")
    assert desktop.cmd_delete_data(near, YES) == {"status": "NOT_FOUND", "home": str(near.home())}
    assert InstallationSecrets(near.home()).get(DATABASE), "perhaps it was moved or renamed, and comes back"


def test_a_pados_that_was_never_started_has_nothing_to_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No folder, and no entry in Windows for it: every start makes both. An entry of another installation says nothing about this one."""
    use_memory(monkeypatch)
    monkeypatch.setattr(key_store, "sys", SimpleNamespace(platform="win32"))
    never, other = _program(tmp_path / "first", tmp_path / "home"), _program(tmp_path / "second", tmp_path / "other")
    InstallationSecrets(other.home()).set(DATABASE, "a password")
    assert desktop.cmd_delete_data(never, YES) == {"status": "NOTHING_THERE", "home": str(never.home())}
    assert not never.home().exists() and InstallationSecrets(other.home()).get(DATABASE)
    monkeypatch.setattr(key_store, "sys", SimpleNamespace(platform="linux"))  # there the list of names lies in the folder itself
    assert desktop.cmd_delete_data(never, YES)["status"] == "NOT_FOUND"


def test_data_that_the_terminal_used_elsewhere_is_not_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """In a terminal ``PADOS_HOME`` of the account comes before the folder that the setup wrote down."""
    use_memory(monkeypatch)
    monkeypatch.setattr(key_store, "sys", SimpleNamespace(platform="win32"))
    program, named = _program(tmp_path / "program", tmp_path / "home"), tmp_path / "named"
    for value in (str(named), "not absolute", ""):
        monkeypatch.setenv("PADOS_HOME", value)
        assert desktop.cmd_delete_data(program, YES)["status"] == "NOTHING_THERE", value
    home_marker.claim(named)
    monkeypatch.setenv("PADOS_HOME", str(named))
    assert desktop.cmd_delete_data(program, YES)["status"] == "NOT_FOUND" and home_marker.read(named) is not None


def test_a_key_store_that_does_not_answer_is_no_proof_that_nothing_is_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def closed(_scope: str, _index: object) -> None:
        raise key_store.KeyStoreError("KEY_STORE_NOT_AVAILABLE")

    monkeypatch.setattr(key_store, "backend", closed)
    assert desktop.cmd_delete_data(_program(tmp_path / "first", tmp_path / "home"), YES)["status"] == "NOT_FOUND"


def test_an_empty_folder_of_another_installation_keeps_its_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty folder names no installation, so Windows is asked for the others."""
    use_memory(monkeypatch)
    one, other = _program(tmp_path / "first", tmp_path / "home"), _program(tmp_path / "second", tmp_path / "home")
    one.home().mkdir()
    InstallationSecrets(one.home()).set(DATABASE, "a password")
    monkeypatch.setattr(desktop, "_programs_that_windows_lists", lambda: [one.root, other.root, tmp_path / "gone"])
    answer = desktop.cmd_delete_data(one, YES)
    assert (answer["status"], answer["code"], answer["others"]) == ("KEPT", "DATA_USED_BY_ANOTHER_INSTALLATION", [str(other.root)])
    assert InstallationSecrets(one.home()).get(DATABASE)
    monkeypatch.setattr(desktop, "_programs_that_windows_lists", lambda: [one.root])
    assert desktop.cmd_delete_data(one, YES)["status"] == "DELETED" and InstallationSecrets(one.home()).get(DATABASE) is None


@pytest.mark.skipif(sys.platform != "win32", reason="the list of installed programs of Windows")
def test_the_list_of_windows_is_only_read() -> None:
    assert all(isinstance(folder, Path) for folder in desktop._programs_that_windows_lists())


def _with_keys(home: Path) -> MemoryKeys:
    InstallationSecrets(home).set(DATABASE, "a password")
    kept = key_store._backend(home)
    assert isinstance(kept, MemoryKeys)
    KeyStore(kept).save("ACME_API_KEY", SecretValue("a-synthetic-key"), "https://api.example.com")
    return kept


def test_the_keys_of_model_services_go_with_the_data_and_stay_with_it(program: Scripted, tmp_path: Path) -> None:
    home = _made(program.home())
    kept = _with_keys(home)
    other = _program(tmp_path / "second", home)
    for item in (program, other):
        home_marker.register(home, item.root)
    assert desktop.cmd_delete_data(program, YES)["status"] == "KEPT" and len(kept.kept) == 2
    other.starter().unlink()
    assert desktop.cmd_delete_data(program, YES)["status"] == "DELETED" and not kept.kept


@pytest.mark.parametrize(("code", "deleted"), [("KEY_STORE_NO_SECRET_SERVICE", True), ("KEY_STORE_NOT_ON_THIS_SYSTEM", True),
                                               ("KEY_STORE_NOT_AVAILABLE", False)])
def test_no_key_store_is_nothing_to_delete_but_a_closed_one_is_a_failure(program: Scripted, monkeypatch: pytest.MonkeyPatch, code: str,
                                                                         deleted: bool) -> None:
    def closed(*_scope: object) -> None:
        raise KeyStoreError(code)

    home = _made(program.home())
    monkeypatch.setattr(key_store, "backend", closed)
    if deleted:
        assert desktop.cmd_delete_data(program, YES)["status"] == "DELETED"
    else:
        with pytest.raises(KeyStoreError):
            desktop.cmd_delete_data(program, YES)
        assert home_marker.read(home) is not None, "so that it can be tried again"


def test_data_that_another_installation_uses_is_not_deleted(program: Scripted, tmp_path: Path) -> None:
    home = _made(program.home())
    other = _program(tmp_path / "second", home)
    for item in (program, other):
        home_marker.register(home, item.root)
    result = desktop.cmd_delete_data(program, YES)
    assert result["code"] == "DATA_USED_BY_ANOTHER_INSTALLATION" and result["others"] == [str(other.root)]
    assert config_file(home).is_file() and ("down", "--unless-in-use") in CALLS, "PADOS is stopped, for its program is removed next"
    other.starter().unlink()  # the other one was uninstalled
    assert desktop.cmd_delete_data(program, YES)["status"] == "DELETED" and not home.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows drops a dot at the end of a name")
@pytest.mark.parametrize("written", ["{0}\\more\\home.", "{0}\\more.\\home", "{0}/more/./home"])
def test_a_data_folder_that_is_written_with_a_dot_is_the_same_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, written: str) -> None:
    use_memory(monkeypatch)
    made, home = _made(tmp_path / "more" / "home"), Path(written.format(tmp_path))
    (made / "data" / "workspace" / "p").mkdir(parents=True)
    (made / "data" / "workspace" / "p" / "file.txt").write_text("x", encoding="ascii")
    closed = made / "backups"
    closed.mkdir()
    subprocess.run(["icacls", str(closed), "/deny", "*S-1-1-0:(RD)"], capture_output=True, check=True)
    try:
        assert desktop_data.open_folders(home) == [home / "backups"]
    finally:
        subprocess.run(["icacls", str(closed), "/remove:d", "*S-1-1-0"], capture_output=True, check=True)
    assert desktop_data.open_folders(home) == []
    assert desktop_data.delete(home) == [] and not made.exists()


@pytest.mark.skipif(sys.platform not in {"win32", "linux"}, reason="only the supported systems")
def test_python_and_node_take_the_same_lock(program: Scripted, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _made(program.home())
    library = Path(__file__).resolve().parents[2] / "packages" / "cli" / "lib" / "lifecycle-lock.js"
    script = (f"require({str(library)!r}).withLifecycle({{home: {str(home)!r}}}, 'up', () => {{console.log('held'); "
              "return new Promise(() => setInterval(() => {}, 1000))})")
    try:
        holder = subprocess.Popen(["node", "-e", script], stdout=subprocess.PIPE)
    except FileNotFoundError:
        pytest.skip("node is not installed")
    try:
        assert holder.stdout is not None and holder.stdout.readline() == b"held\n"
        monkeypatch.setattr(desktop, "_STOP_SECONDS", 0.5)
        with pytest.raises(lifecycle_lock.LifecycleBusy):
            desktop.cmd_delete_data(program, YES)
        assert config_file(home).is_file()
    finally:
        holder.kill()
        holder.wait()
    with lifecycle_lock.lifecycle(home), pytest.raises(lifecycle_lock.LifecycleBusy), lifecycle_lock.lifecycle(home, wait=0.1):
        pass


def test_the_exit_code_tells_an_answer_from_a_program_that_cannot_run() -> None:
    assert desktop.EXIT_CODES == {"KEPT": 3, "FAILED": 4, "NOT_REACHABLE": 5, "NOT_FOUND": 6, "DELETED_WITH_REST": 7, "NOTHING_THERE": 8, "IN_USE": 9}


def test_local_models_that_were_there_first_are_no_obstacle_and_are_never_deleted(tmp_path: Path) -> None:
    """%LOCALAPPDATA%\\pados\\models is the default place of local models and lies in the default data folder."""
    home = tmp_path / "PADOS"
    model = home / "models" / "mine" / "model.onnx"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"model")
    _made(home)
    assert desktop_data.delete(home) == ["models"] and model.read_bytes() == b"model"
