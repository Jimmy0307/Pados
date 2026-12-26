# SPDX-License-Identifier: AGPL-3.0-only
"""The launcher behind the Start menu entries, with a program folder whose ``pados`` answers from a list."""
from __future__ import annotations

import argparse
import io
import json
import os
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from pados.install import address_notice, control_token, desktop, desktop_data, desktop_texts, home_marker, launcher_turn
from pados.install.desktop import DesktopError, Program
from pados.install.desktop_page import ProgressPage
from pados.install.envfile import read_config
from pados.install.home import config_file, ensure_layout
from tests.install.memory_keys import use_memory

Answers = dict[str, Any]


class FakeProgram(Program):
    """Answers per command, the last one again and again; an answer that is an error is raised."""

    def pados(self, home: Path, *arguments: str) -> dict[str, Any]:
        CALLS.append(arguments)
        waiting = ANSWERS.get(arguments[0], [{}])
        answer = waiting.pop(0) if len(waiting) > 1 else waiting[0]
        if arguments[0] == "init" and "--managed-database" in arguments:
            ensure_layout(home)
            config_file(home).write_text("PADOS_API_PORT=8088\n", encoding="utf-8")
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)


CALLS: list[tuple[str, ...]] = []
ANSWERS: dict[str, list[Any]] = {}
UP = {"endpoint": "http://127.0.0.1:8088", "ui": "http://localhost:8088/ui/operator.html"}
ADDRESS = desktop.Address.of(UP)


@pytest.fixture
def program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeProgram:
    CALLS.clear()
    ANSWERS.clear()
    ANSWERS.update({"init": [{"database": {"status": "CURRENT"}}], "up": [UP]})
    use_memory(monkeypatch)
    (tmp_path / "program").mkdir()
    (tmp_path / "program" / "install.txt").write_text(f"home={tmp_path / 'home'}\n", encoding="utf-16")
    return FakeProgram(tmp_path / "program")


def _runtime(folder: Path, digest: str) -> None:
    manifest = folder / "app" / "runtime-manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"files": {"digest": digest}}), encoding="utf-8")


def _installed(program: Program, active: str, offered: str, **current: Any) -> Path:
    home = program.home()
    ensure_layout(home)
    config_file(home).write_text("PADOS_API_PORT=8088\n", encoding="utf-8")
    _runtime(home / "runtime" / "1", active)
    _runtime(program.root / "package" / "runtime", offered)
    (home / "runtime" / "current.json").write_text(json.dumps({"version": "1", "directory": "1", **current}), encoding="utf-8")
    return home


def _go(program: Program, ask: bool = True) -> tuple[str, str | None]:
    return desktop.bring_up(program, program.home(), lambda _: None, lambda _: ask)


def test_the_first_click_sets_up_and_the_next_only_starts(program: FakeProgram) -> None:
    assert _go(program) == (ADDRESS, None)
    assert [call[0] for call in CALLS] == ["init", "up"]
    assert {"--managed-database", "--create-databases", "--browser-pairing", "--yes"} <= set(CALLS[0])
    token = control_token.read(program.home())
    assert token and token not in str(CALLS)
    CALLS.clear()
    _go(program)
    assert [call[0] for call in CALLS] == ["up"] and control_token.read(program.home()) == token


def test_a_setup_that_was_interrupted_is_finished(program: FakeProgram) -> None:
    home = _installed(program, "a", "a")
    (home / home_marker.UNFINISHED).touch()  # PADOS has not run here yet
    ANSWERS["up"] = [DesktopError("MIGRATIONS_PENDING"), UP]
    assert _go(program)[0] == ADDRESS
    assert [call[0] for call in CALLS] == ["up", "init", "up"] and "--migrate" not in str(CALLS)


def test_a_port_that_another_program_took_is_replaced(program: FakeProgram) -> None:
    home = _installed(program, "a", "a")
    config_file(home).write_text("PADOS_API_PORT=8088\nPADOS_IDENTITY_ALLOWED_ORIGINS=http://127.0.0.1:8088\n", encoding="utf-8")
    ANSWERS["up"] = [DesktopError("PORT_IN_USE"), UP]
    _go(program)
    values = read_config(config_file(home))
    port = values["PADOS_API_PORT"]
    assert port != "8088"
    assert values["PADOS_IDENTITY_ALLOWED_ORIGINS"] == f"http://127.0.0.1:{port},http://localhost:{port}"


def test_several_that_start_at_once_can_meet_at_a_port_more_than_once(program: FakeProgram) -> None:
    home = _installed(program, "a", "a")
    ANSWERS["up"] = [DesktopError("PORT_IN_USE")] * 4 + [UP]
    assert _go(program)[0] == ADDRESS and read_config(config_file(home))["PADOS_API_PORT"] != "8088"
    ANSWERS["up"] = [DesktopError("PORT_IN_USE")]
    with pytest.raises(DesktopError, match="START_FAILED"):
        _go(program)


def test_only_the_origins_of_the_old_port_are_changed(program: FakeProgram) -> None:
    home = _installed(program, "a", "a")
    listed = "https://pados.example,http://127.0.0.1:8088,http://localhost:8088,http://localhost:5173"
    config_file(home).write_text(f"PADOS_API_PORT=8088\nPADOS_IDENTITY_ALLOWED_ORIGINS={listed}\n", encoding="utf-8")
    ANSWERS["up"] = [DesktopError("PORT_IN_USE"), DesktopError("PORT_IN_USE"), UP]  # the second change begins at the first new port
    _go(program)
    values = read_config(config_file(home))
    port = values["PADOS_API_PORT"]
    assert values["PADOS_IDENTITY_ALLOWED_ORIGINS"] == \
        f"https://pados.example,http://127.0.0.1:{port},http://localhost:{port},http://localhost:5173"
    assert desktop._moved_origins("https://pados.example", 8088, 5) == "https://pados.example"


@pytest.mark.parametrize("name", ["PADOS_API_PORT", "PADOS_REMOTE_CONFIG"])
def test_a_port_from_the_environment_is_not_changed_in_the_settings(program: FakeProgram, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    home = _installed(program, "a", "a")
    monkeypatch.setenv(name, "8088")
    ANSWERS["up"] = [DesktopError("PORT_IN_USE")]
    with pytest.raises(DesktopError, match="PORT_IN_USE"):
        _go(program)
    assert [call[0] for call in CALLS] == ["up"] and read_config(config_file(home))["PADOS_API_PORT"] == "8088"
    assert address_notice.read(home) is None


@pytest.mark.parametrize("text", ['{"schema": "%s", "from": 1e999, "to": 1, "at": "", "shown": false}' % address_notice.SCHEMA, "[" * 200_000], ids=["number", "depth"])
def test_a_damaged_record_of_a_change_is_no_record(tmp_path: Path, text: str) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / address_notice.RECORD).write_text(text, encoding="utf-8")
    assert address_notice.read(tmp_path) is None


def _opened(program: FakeProgram, monkeypatch: pytest.MonkeyPatch, look: bool) -> dict[str, Any]:
    """Opens PADOS; the last state that the page gave to a browser that ``look``s, and that is asked for by hand otherwise."""
    seen: dict[str, Any] = {}

    class Page(ProgressPage):
        def finish(self, *values: Any) -> None:
            super().finish(*values)
            seen.update(json.loads(_get(self.address + "/state")[1]) if look else self._read())

    monkeypatch.setattr(desktop, "ProgressPage", Page)
    monkeypatch.setattr("pados.install.desktop_page._WAIT_FOR_BROWSER", 0.1)
    monkeypatch.setattr("pados.install.desktop_page._AFTER_DELIVERY", 0.0)
    monkeypatch.setattr(desktop.webbrowser, "open", lambda _: True)
    assert desktop.cmd_open(program, argparse.Namespace(yes=False, json=False, no_browser=False))["status"] == "RUNNING"
    return seen


def test_a_new_port_is_said_until_a_browser_showed_it(program: FakeProgram, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _installed(program, "a", "a")
    monkeypatch.setattr(desktop.local_postgres, "free_port", lambda preferred=0: 50001)
    moved = {"endpoint": "http://127.0.0.1:50001"}
    ANSWERS["up"] = [DesktopError("PORT_IN_USE"), moved]
    desktop.cmd_start(program, argparse.Namespace())  # at sign-in nobody looks
    assert _opened(program, monkeypatch, look=False)["moved"] == {"from": 8088, "to": 50001}
    assert _opened(program, monkeypatch, look=True)["moved"] == {"from": 8088, "to": 50001}
    assert _opened(program, monkeypatch, look=True)["moved"] is None
    assert (address_notice.read(home) or {})["shown"] is True


def test_changes_that_nobody_read_are_one(tmp_path: Path) -> None:
    ensure_layout(tmp_path)
    address_notice.remember(tmp_path, 8088, 5001)
    address_notice.remember(tmp_path, 5001, 5002)
    assert address_notice.unread(tmp_path, 5002) == {"from": 8088, "to": 5002} and address_notice.unread(tmp_path, 9) is None
    address_notice.was_shown(tmp_path)
    address_notice.remember(tmp_path, 5002, 5003)
    assert address_notice.unread(tmp_path, 5003) == {"from": 5002, "to": 5003}
    address_notice.remember(tmp_path, 5003, 5002)  # back at the address that the person knows
    assert address_notice.read(tmp_path) is None


def test_the_status_window_names_the_old_port(monkeypatch: pytest.MonkeyPatch) -> None:
    shown: list[str] = []
    monkeypatch.setattr(desktop_texts, "_box", lambda text, flags: shown.append(text) or 0)
    desktop_texts.show({"status": "RUNNING", "port_changed": {"from": 8088, "to": 50001, "at": "x"}})
    desktop_texts.show({"status": "RUNNING"})
    assert "8088" in shown[0] and "50001" in shown[0] and "8088" not in shown[1]


def test_an_update_that_was_not_tried_is_used_at_another_port(program: FakeProgram) -> None:
    home = _installed(program, "a", "b")
    ANSWERS.update(update=[{"status": "UPDATED", "trial": "NOT_TRIED_PORT_IN_USE"}], up=[DesktopError("PORT_IN_USE"), UP])
    assert _go(program) == (ADDRESS, None)
    assert read_config(config_file(home))["PADOS_API_PORT"] != "8088"


def test_a_new_version_is_put_to_use_and_asks_before_a_migration(program: FakeProgram) -> None:
    _installed(program, "a", "b")
    ANSWERS["update"] = [DesktopError("MIGRATION_CONSENT_REQUIRED"), {"status": "UPDATED"}]
    assert _go(program) == (ADDRESS, None)
    assert CALLS == [("down",), ("update",), ("update", "--migrate"), ("up", "--timeout", "240")]


def test_no_to_the_migration_and_a_failed_update_go_on_with_the_old_version(program: FakeProgram) -> None:
    _installed(program, "a", "b")
    ANSWERS["update"] = [DesktopError("MIGRATION_CONSENT_REQUIRED")]
    assert _go(program, ask=False) == (ADDRESS, "UPDATE_POSTPONED")
    ANSWERS["update"] = [DesktopError("UPDATE_ROLLED_BACK")]
    assert _go(program) == (ADDRESS, "UPDATE_ROLLED_BACK")
    ANSWERS["update"] = [DesktopError("UPDATE_NOT_UNDONE")]
    CALLS.clear()
    with pytest.raises(DesktopError, match="UPDATE_NOT_UNDONE"):
        _go(program)
    assert ("up", "--timeout", "240") not in CALLS


def test_a_version_that_failed_here_is_not_tried_at_every_start(program: FakeProgram) -> None:
    home = _installed(program, "a", "b", refused=["b"])
    assert not desktop.update_waits(program, home)


def test_sign_in_starts_nothing_that_needs_the_owner(program: FakeProgram) -> None:
    options = argparse.Namespace()
    assert desktop.cmd_start(program, options)["status"] == "WAITS_FOR_THE_OWNER"
    _installed(program, "a", "b")
    assert desktop.cmd_start(program, options)["status"] == "WAITS_FOR_THE_OWNER"
    assert CALLS == []


def test_the_command_gets_no_settings_that_change_what_it_loads(program: FakeProgram, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("NODE_OPTIONS", "PYTHONPATH", "PADOS_CLI_DEV", "PADOS_RUNTIME_PACKAGE_DIR", "node_path"):
        monkeypatch.setenv(name, "planted")
    environment = program.environment(program.home())
    assert "planted" not in environment.values() and environment["PADOS_HOME"] == str(program.home())


def test_the_pairing_code_is_behind_the_hash_and_a_refusal_opens_the_plain_page(
        program: FakeProgram, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _installed(program, "a", "a")
    assert desktop.page_address(ADDRESS, home) == UP["ui"]  # no token yet
    control_token.rotate(home)
    assert desktop.page_address(desktop.Address("http://127.0.0.1:1", UP["ui"]), home) == UP["ui"]  # nobody answers


def test_the_token_goes_to_the_number_and_the_person_to_the_name(program: FakeProgram, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    class Opener:
        def open(self, request: Any, timeout: float) -> io.BytesIO:
            asked.append(request.full_url)
            return io.BytesIO(b'{"pairing_code": "one-time"}')

    home = _installed(program, "a", "a")
    control_token.rotate(home)
    monkeypatch.setattr(desktop.urllib.request, "build_opener", lambda *_: Opener())
    assert desktop.page_address(ADDRESS, home) == UP["ui"] + "#pair=one-time"
    assert asked == ["http://127.0.0.1:8088/identity/v1/pairing-codes"]
    # Another program may hold the name: `pados` then answers with the number, and nobody is sent to the name.
    assert desktop.Address.of({"endpoint": UP["endpoint"]}).page == UP["endpoint"] + desktop.PAGE


def _get(address: str, host: str | None = None) -> tuple[int, str]:
    request = urllib.request.Request(address, headers={"Host": host} if host else {})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, ""


def test_the_progress_page_answers_only_its_own_address(tmp_path: Path) -> None:
    with ProgressPage(tmp_path / "stop") as page:
        assert _get(page.address)[0] == 200
        origin = page.address.rsplit("/", 1)[0]
        assert _get(origin + "/")[0] == _get(origin + "/state")[0] == 404
        assert _get(page.address, host="evil.example")[0] == 404
        page.step("setup")
        assert json.loads(_get(page.address + "/state")[1]) == {"state": "WORKING", "step": "setup"}
        page.finish("http://127.0.0.1:1/x", None)
        assert json.loads(_get(page.address + "/state")[1])["address"] == "http://127.0.0.1:1/x"


def test_stop_ends_a_page_that_nobody_looks_at(tmp_path: Path) -> None:
    ensure_layout(tmp_path)
    entered = threading.Event()

    def show() -> None:
        with ProgressPage(desktop_data.stop_file(tmp_path)) as page:
            page.fail("X", "", "")
            entered.set()

    thread = threading.Thread(target=show, daemon=True)
    thread.start()
    assert entered.wait(5)
    desktop_data.ask_pages_to_end(tmp_path)
    thread.join(10)
    assert not thread.is_alive()


def test_deleting_the_data_leaves_what_is_not_ours(program: FakeProgram) -> None:
    home_marker.claim(program.home())
    home = _installed(program, "a", "a")
    control_token.rotate(home)
    (home / "my notes.txt").write_text("keep", encoding="utf-8")
    assert desktop_data.delete(home) == ["my notes.txt"]
    assert (home / "my notes.txt").read_text(encoding="utf-8") == "keep"


def test_a_folder_that_is_not_a_pados_home_is_not_deleted(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    with pytest.raises(desktop_data.NotAPadosHome):
        desktop_data.delete(tmp_path)
    assert (tmp_path / "data").is_dir() and desktop_data.delete(tmp_path / "missing") == []


def test_delete_needs_a_clear_yes(program: FakeProgram) -> None:
    with pytest.raises(DesktopError, match="CONSENT_REQUIRED"):
        desktop.cmd_delete_data(program, argparse.Namespace(yes=False))


@pytest.fixture
def turn(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], bool]]:
    """The turn of a start program that waits for this program. The result takes it, as the start program does at its limit."""
    if os.name != "nt":
        pytest.skip("the start program exists on Windows only")
    import ctypes

    kernel32, name = ctypes.WinDLL("kernel32"), f"Local\\pados-test-turn-{os.getpid()}"
    kernel32.CreateEventW.restype = ctypes.c_void_p
    event = ctypes.c_void_p(kernel32.CreateEventW(None, False, True, name + "-answer"))
    monkeypatch.setenv("PADOS_LAUNCHER_EVENT", name)
    launcher_turn.take.cache_clear()
    yield lambda: bool(kernel32.WaitForSingleObject(event, 0) == 0)
    launcher_turn.take.cache_clear()
    kernel32.CloseHandle(event)


def test_after_an_answer_the_start_program_gives_none(program: FakeProgram, turn: Callable[[], bool], monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(desktop, "this_program", lambda: program)
    assert desktop.main(["status", "--json"]) == 0 and json.loads(capsys.readouterr().out)["status"] == "NOT_SET_UP"
    assert not turn()


def test_at_the_limit_only_the_start_program_answers(program: FakeProgram, turn: Callable[[], bool], monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(desktop, "this_program", lambda: program)
    assert turn()
    assert desktop.main(["status", "--json"]) == 42 and capsys.readouterr().out == ""


@pytest.mark.parametrize("command", ["status", "stop"])
def test_a_message_box_is_an_answer_too(program: FakeProgram, turn: Callable[[], bool], monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    """A box that a person leaves open past the limit must not get a second one behind it that says "timed out"."""
    monkeypatch.setattr(desktop, "this_program", lambda: program)
    seen: list[bool] = []
    monkeypatch.setattr(desktop_texts, "show", lambda _result: seen.append(turn()))
    assert desktop.main([command]) != 42 and seen == [False]


def test_no_message_box_when_the_start_program_was_first(program: FakeProgram, turn: Callable[[], bool], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "this_program", lambda: program)
    monkeypatch.setattr(desktop_texts, "show", lambda _result: pytest.fail("the start program has given the answer"))
    assert turn() and desktop.main(["status"]) == 42


def test_the_answer_leaves_before_the_program_ends(program: FakeProgram, monkeypatch: pytest.MonkeyPatch) -> None:
    class Pipe(io.StringIO):
        flushed = ""

        def flush(self) -> None:
            self.flushed = self.getvalue()

    pipe = Pipe()
    monkeypatch.setattr(desktop, "this_program", lambda: program)
    monkeypatch.setattr("sys.stdout", pipe)
    desktop.main(["status", "--json"])
    assert json.loads(pipe.flushed)["status"] == "NOT_SET_UP"


def test_a_start_is_over_for_the_limit_when_the_server_runs(program: FakeProgram, turn: Callable[[], bool],
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Without --json, too: at sign-in the limit must not report a start that worked. ``open`` goes on: there a person is waited for."""
    told: list[str] = []
    monkeypatch.setattr(desktop, "_tell_launcher_that_it_runs", lambda: told.append("up"))
    desktop.bring_up(program, program.home(), lambda _: None, lambda _: False)
    assert turn(), "open has not taken it"
    with pytest.raises(DesktopError, match="ENDED_AT_THE_LIMIT"):
        desktop.bring_up(program, program.home(), lambda _: None, lambda _: False, last=True)
    assert told == ["up"], "the start program ends the server too, and must not hear that it may stay"


@pytest.mark.skipif(os.name != "nt", reason="the start program exists on Windows only")
def test_the_start_program_is_told_that_the_server_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import ctypes

    kernel32, name = ctypes.WinDLL("kernel32"), f"Local\\pados-test-{os.getpid()}"
    kernel32.CreateEventW.restype = ctypes.c_void_p
    event = ctypes.c_void_p(kernel32.CreateEventW(None, True, False, name))
    monkeypatch.setenv("PADOS_LAUNCHER_EVENT", name)
    try:
        assert kernel32.WaitForSingleObject(event, 0) == 258  # not signalled
        desktop._tell_launcher_that_it_runs()
        assert kernel32.WaitForSingleObject(event, 0) == 0
        assert "PADOS_LAUNCHER_EVENT" not in Program(tmp_path).environment(tmp_path), "no other program may say so"
    finally:
        kernel32.CloseHandle(event)
    monkeypatch.setenv("PADOS_LAUNCHER_EVENT", name + "-gone")
    desktop._tell_launcher_that_it_runs()  # an older or missing start program is no error
