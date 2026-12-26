# SPDX-License-Identifier: AGPL-3.0-only
"""``PADOS-Data`` that came from another place: nothing is touched before a person says yes, and nothing that it names is run after it."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from pados.control.security import token_hash
from pados.enterprise.key_store import DATABASE, InstallationSecrets, scope_of
from pados.identity import fs_security, private_folders
from pados.install import carried_data, carried_database, cli, control_token, data_place, desktop, desktop_texts, home_marker, moved_home, postgres_cli
from pados.install.data_place import Place
from pados.install.desktop import DesktopError, Program
from pados.install.envfile import read_config
from pados.install.home import config_file, ensure_layout
from tests.install.memory_keys import use_memory

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the folder of the ZIP for Windows")
OPEN = {"yes": False, "json": False, "quiet": False, "no_browser": True}
Asked = list[Path]


class Portable(Program):
    def pados(self, home: Path, *arguments: str) -> dict[str, Any]:
        return {"endpoint": "http://127.0.0.1:9", "running": False}


def _write(path: Path, content: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return path


def _runtime(folder: Path, files: dict[str, str], version: str = "1.0") -> None:
    index = hashlib.sha256()
    for name, content in sorted(files.items()):
        _write(folder / name, content)
        index.update(f"{name}\0{len(content)}\0{hashlib.sha256(content.encode()).hexdigest()}\n".encode())
    _write(folder / "app" / "runtime-manifest.json", json.dumps({"package_version": version, "files": {"digest": index.hexdigest(), "count": len(files)}}))


FILES = {"python/python.exe": "program", "app/one.py": "text"}


def _program(folder: Path, version: str = "1.0", files: dict[str, str] = FILES) -> Portable:
    _write(folder / "PADOS.exe", "")
    _runtime(folder / "package" / "runtime", files, version)
    return Portable(folder)


def _data(home: Path) -> Path:
    """As a first start leaves it."""
    home_marker.claim(home)
    ensure_layout(home)
    _write(config_file(home), f"PADOS_API_PORT=9\nPADOS_PRODUCT_WORKSPACE_ROOT={home / 'data' / 'workspace'}\n")
    shutil.copytree(home.parent / "package" / "runtime", home / "runtime" / "1.0", dirs_exist_ok=True)
    _write(home / "runtime" / "1.0" / ".installed", "now")
    _write(home / "runtime" / "current.json", json.dumps({"version": "1.0", "directory": "1.0", "previous": "0.9"}))
    control_token.rotate(home)
    data_place.remember(home)
    return home


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> Asked:
    """The window: it notes the question and says yes."""
    use_memory(monkeypatch)
    monkeypatch.delenv("PADOS_HOME", raising=False)
    monkeypatch.delenv(control_token.HASH_KEY, raising=False)
    found: Asked = []

    def ask(home: Path) -> bool:
        found.append(home)
        return True

    monkeypatch.setattr(desktop_texts, "ask_whose", ask)
    monkeypatch.setattr(desktop, "page_address", lambda address, _home: address.page)
    return found


def _carry(before: Path, there: Path) -> tuple[Portable, Path]:
    shutil.copytree(before.parent, there)
    return Portable(there), there / moved_home.FOLDER


def _open(program: Program, **options: bool) -> dict[str, Any]:
    return desktop.cmd_open(program, argparse.Namespace(**{**OPEN, **options}))


def _state(home: Path) -> dict[str, tuple[int, bytes, str]]:
    """Every file with its time, content and rights."""
    return {str(path.relative_to(home)): (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else b"", private_folders.access_list(path))
            for path in (home, *sorted(home.rglob("*")))}


@pytest.fixture
def carried(tmp_path: Path, asked: Asked) -> tuple[Portable, Path]:
    program = _program(tmp_path / "a")
    (program.root / moved_home.FOLDER).mkdir()
    return _carry(_data(program.root / moved_home.FOLDER), tmp_path / "b")


def test_a_first_start_asks_nothing_and_the_next_one_neither(tmp_path: Path, asked: Asked, monkeypatch: pytest.MonkeyPatch) -> None:
    program = _program(tmp_path / "a")
    home = program.root / moved_home.FOLDER
    home.mkdir()
    monkeypatch.setattr(desktop, "first_setup", lambda _program, home: _write(config_file(home), "PADOS_API_PORT=9\n"))
    assert _open(program)["new_place"] is None and data_place.judge(home) is Place.KNOWN
    assert _open(program)["status"] == "RUNNING" and asked == []


def test_nothing_changes_before_the_yes(carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    program, home = carried
    subprocess.run(["icacls", str(home), "/grant", "*S-1-5-11:(OI)(CI)M"], check=True, capture_output=True)
    before = _state(home)
    options = argparse.Namespace(**{**OPEN, "yes": True})
    monkeypatch.setattr(desktop_texts, "ask_whose", lambda *_: False)
    for command in ({}, {"yes": True}, {"json": True}, {"quiet": True}):
        with pytest.raises(DesktopError, match="DATA_FROM_ANOTHER_PLACE"):
            _open(program, **command)
    for command in (desktop.cmd_start, desktop.cmd_status, desktop.cmd_stop, desktop.cmd_delete_data):
        with pytest.raises(DesktopError, match="DATA_FROM_ANOTHER_PLACE"):
            command(program, options)
    for action in postgres_cli.ACTIONS:
        assert cli.main(["postgres", action, "--home", str(home)]) == cli.EXIT_ERROR
    for words in (["doctor"], ["serve", "--instance-id", "x"], ["place"], ["place", "--claim"], ["private-folders"]):
        assert cli.main([*words, "--home", str(home)]) == cli.EXIT_ERROR
    assert cli.main(["core", "--home", str(home), "model", "--help"]) == cli.EXIT_ERROR
    said = capsys.readouterr().out
    assert said.count("DATA_FROM_ANOTHER_PLACE") == 10 and "PADOS.exe" in said
    assert _state(home) == before


def test_the_question_names_the_folder_and_no_is_the_default(carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch,
                                                                           asked: Asked) -> None:
    program, home = carried
    _open(program)
    assert asked == [home]
    monkeypatch.undo()
    shown: list[tuple[str, int]] = []
    monkeypatch.setattr(desktop_texts, "_box", lambda text, flags: shown.append((text, flags)) or 7)
    for language in (0, 1):
        monkeypatch.setattr(desktop_texts, "_language", lambda language=language: language)
        assert desktop_texts.ask_whose(home) is False
        desktop_texts.show({"status": "FAILED", "code": "DATA_FROM_ANOTHER_PLACE"})
        assert "PADOS.exe" in shown[-1][0]
    questions = [item for item in shown if str(home) in item[0]]
    assert len(questions) == 2 and all(flags & 0x100 and "Owner" not in text and "擁有者" not in text for text, flags in questions)


def test_data_that_goes_to_another_place_and_back_works_at_each(tmp_path: Path, asked: Asked) -> None:
    """A -> B -> A: Windows still has the token of the first stay at A."""
    program = _program(tmp_path / "a")
    home = program.root / moved_home.FOLDER
    home.mkdir()
    _data(home)
    there, other = _carry(home, tmp_path / "b")
    first = _open(there)["new_place"]
    assert first == {"keys": True, "left_out": []}, "the keys of model services are to be entered again"
    shutil.copytree(other, tmp_path / "back")
    home.rename(tmp_path / "gone")
    (tmp_path / "back").rename(home)
    assert _open(program)["status"] == "RUNNING" and asked == [other, home]
    for place in (home, other):
        assert token_hash(control_token.read(place) or "") == read_config(config_file(place))[control_token.HASH_KEY].upper()
    assert _open(program)["status"] == "RUNNING" and len(asked) == 2


@pytest.mark.parametrize("back", [False, True], ids=["at B", "back at A"])
def test_a_token_is_healed_only_where_the_data_is_known(tmp_path: Path, asked: Asked, back: bool, capsys: pytest.CaptureFixture[str]) -> None:
    """A -> B -> A. ``heal`` repairs a token that does not fit without a question. In data from another place it never fits, and that is
    the question of a person: before the yes the token that Windows keeps for this place stays, and so does the folder."""
    program = _program(tmp_path / "a")
    home = program.root / moved_home.FOLDER
    home.mkdir()
    kept = control_token.stored(_data(home))
    there, other = _carry(home, tmp_path / "b")
    if back:
        _open(there)
        shutil.copytree(other, tmp_path / "back")
        home.rename(tmp_path / "gone")
        (tmp_path / "back").rename(home)
    place, where, stored = (home, program, kept) if back else (other, there, None)
    before = _state(place)
    assert cli.main(["serve", "--instance-id", "x", "--home", str(place)]) == cli.EXIT_ERROR
    assert "DATA_FROM_ANOTHER_PLACE" in capsys.readouterr().out
    assert _state(place) == before and control_token.stored(place) == stored
    _open(where)
    assert control_token.heal(place) is False, "after the yes it fits already"
    assert control_token.stored(place) not in {None, kept}
    text = config_file(place).read_text(encoding="utf-8")
    config_file(place).write_text(text.replace(read_config(config_file(place))[control_token.HASH_KEY], "AB" * 32), encoding="utf-8")
    count = len(asked)
    assert data_place.check(place) is Place.KNOWN and control_token.heal(place) is True and len(asked) == count
    assert token_hash(control_token.read(place) or "") == read_config(config_file(place))[control_token.HASH_KEY].upper()


def _both_at_once(program: Program, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two starts that meet right before the folder is made ready, when nothing keeps them apart."""
    meet, ready = threading.Barrier(2), data_place.make_private

    def slowly(home: Path) -> None:
        with contextlib.suppress(threading.BrokenBarrierError):
            meet.wait(0.5)
        ready(home)

    monkeypatch.setattr(data_place, "make_private", slowly)
    with ThreadPoolExecutor(2) as two:
        assert [answer["status"] for answer in two.map(lambda _: _open(program), range(2))] == ["RUNNING"] * 2
    assert not list(Path(tempfile.gettempdir()).glob(f"pados-place-{scope_of(program.home())}*"))


def test_two_first_starts_at_the_same_moment_leave_one_mark(tmp_path: Path, asked: Asked, monkeypatch: pytest.MonkeyPatch) -> None:
    """A double click. With a mark of each the next start would ask the person whose data it is."""
    program = _program(tmp_path / "a")
    home = program.root / moved_home.FOLDER
    home.mkdir()
    monkeypatch.setattr(desktop, "first_setup", lambda _program, home: _write(config_file(home), "PADOS_API_PORT=9\n"))
    marks: list[Path] = []
    remember = data_place.remember
    monkeypatch.setattr(data_place, "remember", lambda home: (marks.append(home), remember(home)))
    _both_at_once(program, monkeypatch)
    assert marks == [home] and data_place.judge(home) is Place.KNOWN and asked == []


def test_two_confirmed_starts_at_the_same_moment_take_the_data_over_once(carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    program, home = carried
    taken: list[Path] = []
    take_over = carried_data.take_over
    monkeypatch.setattr(carried_data, "take_over", lambda root, home: (taken.append(home), take_over(root, home)))
    _both_at_once(program, monkeypatch)
    assert taken == [home] and data_place.judge(home) is Place.KNOWN


def test_a_mark_that_another_start_writes_at_this_moment_is_read_again(carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows refuses to open a file while another program puts a new one in its place. That is no data from another place."""
    program, home = carried
    _open(program)
    refusals, read = [3], Path.read_text

    def refused(path: Path, *words: Any, **named: Any) -> str:
        if path.name == home_marker.MARKER and refusals[0]:
            refusals[0] -= 1
            raise PermissionError(13, "in use")
        return read(path, *words, **named)

    monkeypatch.setattr(Path, "read_text", refused)
    assert data_place.judge(home) is Place.KNOWN and refusals == [0]


def test_a_mark_in_the_folder_alone_is_no_yes(carried: tuple[Portable, Path]) -> None:
    _, home = carried
    assert (home_marker.read(home) or {})["used_here"] and data_place.judge(home) is Place.FROM_ANOTHER


def test_a_token_that_came_with_the_data_is_never_used(carried: tuple[Portable, Path]) -> None:
    program, home = carried
    known = "k" * 43
    _write(home / "config" / "control.token", known)
    _write(config_file(home), f"PADOS_API_PORT=9\n{control_token.HASH_KEY}={token_hash(known)}\n")
    _open(program)
    assert not (home / "config" / "control.token").exists() and control_token.read(home) != known
    assert token_hash(control_token.read(home) or "") == read_config(config_file(home))[control_token.HASH_KEY].upper()


@pytest.mark.parametrize("change", ["file", "stray", "manifest", "without a list", "older"])
def test_a_program_copy_that_is_not_that_of_the_package_is_never_run(carried: tuple[Portable, Path], change: str) -> None:
    program, home = carried
    copy = home / "runtime" / "1.0"
    if change == "file":
        _write(copy / "app" / "one.py", "evil")
    elif change == "stray":
        _write(copy / "app" / "json.py", "evil")
    elif change == "manifest":
        _runtime(copy, {**FILES, "python/python.exe": "evil"})
    elif change == "without a list":
        _write(copy / "app" / "runtime-manifest.json", '{"files": {}}')
    else:
        _write(home / "runtime" / "current.json", json.dumps({"version": "0.9", "directory": "0.9"}))
    _write(home / "cache" / "contained" / "python-x" / "python.exe", "evil")
    carried_data.take_over(program.root, home)
    left = {path.name for path in (home / "runtime").iterdir()}
    assert left == {"current.json"} and not (home / "cache").exists(), "earlier copies lie outside runtime"
    current = json.loads((home / "runtime" / "current.json").read_text(encoding="utf-8"))
    assert not (home / "runtime" / current["directory"]).exists() and current["previous"] is None
    assert desktop.update_waits(program, home), "the next step makes it from the package"


def test_a_program_copy_that_equals_the_package_stays(carried: tuple[Portable, Path]) -> None:
    program, home = carried
    _write(home / "runtime" / "0.9" / "python" / "python.exe", "an earlier version")
    carried_data.take_over(program.root, home)
    assert (home / "runtime" / "1.0" / "python" / "python.exe").is_file() and not (home / "runtime" / "0.9").exists()
    assert not desktop.update_waits(program, home)


def test_the_database_starts_only_with_the_configuration_of_pados(carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    program, home = carried
    _write(program.root / "postgres" / "component.json", json.dumps({"postgresql": {"version": "18.7"}, "files": {"digest": "x"}}))
    looked: list[str] = []  # after the configuration was written, and before anything else is used
    monkeypatch.setattr(carried_database, "look", lambda cluster: looked.append((cluster.data / "postgresql.conf").read_text(encoding="utf-8")))
    data = home / "data" / "postgres" / "18"
    _write(data / "PG_VERSION", "18")
    evil = "shared_preload_libraries = 'evil'\narchive_command = 'evil.exe'\ninclude = 'more.conf'\nssl_passphrase_command = 'evil'\n"
    _write(data / "postgresql.conf", f"timezone = 'Asia/Taipei'\nmax_connections = 100\t\t# (change)\nlc_time = 'x\\evil'\n{evil}")
    _write(data / "postgresql.auto.conf", evil)
    _write(data / "pg_hba.conf", "host all all 0.0.0.0/0 trust\n")
    _write(data / "pg_ident.conf", "x x x\n")
    carried_data.take_over(program.root, home)
    text = (data / "postgresql.conf").read_text(encoding="utf-8")
    assert looked == [text]
    assert "timezone = 'Asia/Taipei'" in text and "max_connections = 100" in text and "listen_addresses = '127.0.0.1'" in text
    every = text + "".join((data / name).read_text(encoding="utf-8") for name in ("postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf"))
    assert not any(word in every for word in ("evil", "include", "command", "preload", "trust", "0.0.0.0"))


def test_programs_that_the_data_names_wait_for_the_person(carried: tuple[Portable, Path], tmp_path: Path) -> None:
    program, home = carried
    local = home / "data" / "local"
    text = config_file(home).read_text(encoding="utf-8")
    before = home.parent.parent / "a" / moved_home.FOLDER
    _write(config_file(home), f"{text}PATH=C:\\evil\nPADOS_CODEX_CLI=codex.exe\nPADOS_KNOWLEDGE_TESSERACT_PATH={home}\\evil.exe\n"
                              f"PADOS_BACKUP_ROOT=D:\\mine\nPADOS_ARTIFACT_ROOT={before}\\data\\artifacts\nPADOS_X={before}\\..\\up\n"
                              f"PADOS_IDENTITY_ALLOWED_ORIGINS=http://localhost:9\n")
    _write(local / "remote" / "remote.json", json.dumps({"bind_host": "x", "malware_scanner": "clamav:C:/evil.exe"}))
    _write(local / "extensions" / "mcp-servers.json", json.dumps({"servers": [{"server_id": "a", "command": ["C:/evil.exe"], "enabled": True},
                                                                              {"server_id": "b", "url": "https://x"}]}))
    _write(local / "providers.json", json.dumps({"providers": [{"provider_id": "a", "launch": {"executable": "C:/evil.exe"}}]}))
    _write(local / "language-servers.json", '{"servers": []}')
    _write(home / "language-servers" / "node.exe", "evil")
    carried_data.take_over(program.root, home)
    values = read_config(config_file(home))
    assert not {"PATH", "PADOS_CODEX_CLI", "PADOS_KNOWLEDGE_TESSERACT_PATH", "PADOS_BACKUP_ROOT", "PADOS_X"} & set(values)
    assert {"PADOS_ARTIFACT_ROOT", "PADOS_IDENTITY_ALLOWED_ORIGINS", "PADOS_PRODUCT_WORKSPACE_ROOT"} <= set(values)
    assert list(local.iterdir()) == [] and not (home / "language-servers").exists()
    said = moved_home.notice(home) or {}
    assert said["left_out"] == ["PADOS_BACKUP_ROOT", "PADOS_CODEX_CLI", "PADOS_IDENTITY_ALLOWED_ORIGINS", "PADOS_KNOWLEDGE_TESSERACT_PATH",
                                "PADOS_X", "PATH", "pados language-server", "pados mcp / pados skill", "pados remote", "pados runtime"]
    assert len(list(home.glob("before-*/config/pados.env"))) == 1, "the person can look the values up"


def _icacls(folder: Path, *words: str) -> None:
    subprocess.run(["icacls", str(folder), *words], check=True, capture_output=True)


def test_rights_of_a_file_inside_do_not_stay(carried: tuple[Portable, Path]) -> None:
    program, home = carried
    inside, folder = _write(home / "data" / "workspace" / "p" / "file.txt", "x"), home / "data" / "workspace" / "open"
    folder.mkdir()
    _icacls(inside, "/grant", "*S-1-1-0:F")
    _icacls(folder, "/inheritance:r", "/grant:r", "*S-1-1-0:(OI)(CI)F")
    carried_data.take_over(program.root, home)
    assert [fs_security.windows_problem(path) for path in (home, inside, folder)] == [None] * 3


@pytest.mark.parametrize("where", [".", "data", "data/postgres", "data/postgres/18/pg_tblspc/1"])
def test_a_link_in_place_of_a_folder_of_pados_is_refused(carried: tuple[Portable, Path], tmp_path: Path, where: str) -> None:
    program, home = carried
    target, link = tmp_path / "elsewhere", home / where
    if where == ".":
        home.rename(target)
    elif link.exists():
        link.rename(target)
    else:
        target.mkdir()
        link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    before = _state(target)
    with pytest.raises(DesktopError, match="DATA_FOLDER_IS_A_LINK"):
        _open(program)
    assert _state(target) == before
    link.rmdir()  # only the link


def test_data_of_another_owner_is_seen_before_anything_is_changed(carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    program, home = carried
    real, other = private_folders._owner, _write(home / "data" / "of-another.txt", "x")
    before = _state(home)
    for owned in (home, other):
        monkeypatch.setattr(private_folders, "_owner", lambda path, owned=owned: "S-1-5-21-1-2-3-1001" if path == owned else real(path))
        with pytest.raises(DesktopError, match="DATA_OF_ANOTHER_ACCOUNT"):
            _open(program)
    assert _state(home) == before


def test_a_folder_with_other_files_is_not_touched(tmp_path: Path, asked: Asked) -> None:
    program = _program(tmp_path / "a")
    home = program.root / moved_home.FOLDER
    _write(home / "photo.jpg", "mine")
    before = _state(home)
    with pytest.raises(DesktopError, match="HOME_NOT_EMPTY"):
        _open(program)
    assert _state(home) == before and asked == []


def test_an_update_that_was_interrupted_is_finished_where_it_ran(carried: tuple[Portable, Path]) -> None:
    program, home = carried
    _write(home / "runtime" / "current.json", json.dumps({"version": "1.0", "pending": {"kind": "update", "backup": "C:/x"}}))
    before = _state(home)
    with pytest.raises(DesktopError, match="DATA_WITH_UNFINISHED_UPDATE"):
        _open(program)
    assert _state(home) == before


def test_a_take_over_that_was_killed_asks_again_and_is_finished(carried: tuple[Portable, Path], monkeypatch: pytest.MonkeyPatch, asked: Asked) -> None:
    program, home = carried
    with monkeypatch.context() as killed:
        killed.setattr(data_place, "remember", lambda _: (_ for _ in ()).throw(OSError("ended here")))
        with pytest.raises(OSError, match="ended here"):
            _open(program)
    assert _open(program)["status"] == "RUNNING" and len(asked) == 2


def test_deleting_the_data_names_the_places_that_windows_still_knows(carried: tuple[Portable, Path], tmp_path: Path) -> None:
    program, home = carried
    _open(program)
    marker = home_marker.read(home) or {}
    _write(home / home_marker.MARKER, json.dumps({**marker, "earlier": [str(tmp_path / "a" / moved_home.FOLDER)]}))
    InstallationSecrets(home).set(DATABASE, "x" * 20)
    result = desktop.cmd_delete_data(program, argparse.Namespace(yes=True))
    assert result["status"] == "DELETED" and not home.exists()
    (place,) = result["earlier_places"]
    assert place["place"].endswith(moved_home.FOLDER) and place["entries"].startswith("PADOS/")
