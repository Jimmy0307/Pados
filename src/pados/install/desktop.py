# SPDX-License-Identifier: AGPL-3.0-only
"""The Start menu entries of the Windows installer: ``python -m pados.install.desktop open|start|status|stop|delete-data``.

``open`` does everything a person would otherwise type: the first setup, an update after a new version was installed, the
start, and pairing this computer's browser. It has no window of its own; a page in the browser shows what happens
(``pados.install.desktop_page``). It uses only the ``pados`` command that lies beside it.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import urllib.request
import webbrowser
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlsplit

import psutil  # type: ignore[import-untyped]

from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.enterprise import key_store
from pados.enterprise.key_store import KeyStoreError
from pados.identity.private_folders import FolderOfAdministrators
from pados.install import address_notice, carried_data, control_token, data_place, desktop_data, desktop_texts, home_marker, launcher_turn, local_postgres, moved_home
from pados.install.config_edit import update_config
from pados.install.desktop_page import ProgressPage
from pados.install.envfile import ConfigFileError, read_config
from pados.install.data_place import Place
from pados.install.home import config_file, resolve_home
from pados.install.lifecycle_lock import LifecycleBusy, lifecycle

RECORD = "install.txt"
PAGE = "/ui/operator.html"
DEFAULT_PORT = 8088
ORIGINS_KEY, PORT_KEY = "PADOS_IDENTITY_ALLOWED_ORIGINS", "PADOS_API_PORT"
_COMMAND_SECONDS = 5 * 3600  # a backup before an update can take long
_OTHER_START_SECONDS = 900.0
_STOP_SECONDS = 30.0
_LIST_OF_PROGRAMS = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
_START_TRIES = 6  # several PADOS that start at once can meet at a port more than once
_NEVER_FINISHED = frozenset({"DATABASE_MISSING", "MIGRATIONS_PENDING"})
# 1 stays for a program that could not run at all: the uninstaller must tell the two apart (packages/installer/pados.nsi).
_LAUNCHER_EVENT, _EVENT_MODIFY_STATE = launcher_turn.EVENT, 0x0002
ENDED_AT_THE_LIMIT = 42  # the code of the start program for it
EXIT_CODES = {"KEPT": 3, "FAILED": 4, "NOT_REACHABLE": 5, "NOT_FOUND": 6, "DELETED_WITH_REST": 7, "NOTHING_THERE": 8, "IN_USE": 9}
Step = Callable[[str], None]


class DesktopError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class Address(NamedTuple):
    """``endpoint`` is for this program, which sends the control token only to the number. ``page`` is for the person: it has the
    name localhost, which a security key needs, when `pados` found that the name leads to this very server."""

    endpoint: str
    page: str

    @classmethod
    def of(cls, answer: Mapping[str, Any]) -> Address:
        endpoint = str(answer["endpoint"])
        return cls(endpoint, str(answer.get("ui") or endpoint + PAGE))


@dataclass(frozen=True)
class Program:
    """The program folder that the installer or the portable ZIP made."""

    root: Path

    def starter(self) -> Path:
        return self.root / "cli" / "bin" / "pados.js"

    def record(self) -> dict[str, str]:
        """``key=value`` lines in UTF-16, as the installer writes them. The portable ZIP has none."""
        try:
            text = (self.root / RECORD).read_text(encoding="utf-16")
        except (OSError, UnicodeError):
            return {}
        return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    def home(self) -> Path:
        """The folder that the setup wrote down, else ``PADOS_HOME``, else ``PADOS-Data`` beside a portable program, else the usual one."""
        named = self.record().get("home", "").strip()
        if not named and not os.environ.get("PADOS_HOME", "").strip():
            named = str(moved_home.beside(self.root) or "")
        return resolve_home({**os.environ, "PADOS_HOME": named} if named else None)

    def environment(self, home: Path) -> dict[str, str]:
        """Without settings for developers and without options that would change what Node or Python load."""
        dropped = ("PADOS_CLI_DEV", _LAUNCHER_EVENT, "PADOS_RUNTIME_PACKAGE_DIR", "NODE_", "PYTHON")
        kept = {key: value for key, value in os.environ.items() if not key.upper().startswith(dropped)}
        return {**kept, "PADOS_HOME": str(home)}

    def pados(self, home: Path, *arguments: str) -> dict[str, Any]:
        """Run one ``pados`` command; its JSON answer, or ``DesktopError`` with the code that it gave."""
        node = self.root / "node" / ("node.exe" if os.name == "nt" else "node")
        command = [str(node), str(self.starter()), *arguments, "--json", "--non-interactive"]
        try:
            answer = json.loads(_output(command, self.root, self.environment(home)))
        except (OSError, subprocess.TimeoutExpired, ValueError):
            raise DesktopError("PROGRAM_NOT_USABLE") from None
        if not isinstance(answer, dict) or answer.get("ok") is False:
            raise DesktopError(str(answer.get("code", "PROGRAM_NOT_USABLE")), str(answer.get("cause", "")))
        return answer


def _output(command: list[str], directory: Path, environment: dict[str, str]) -> bytes:
    """What the command printed. At the limit it is ended together with what it started: something that still held its output
    would keep this program waiting without an end."""
    with subprocess.Popen(command, cwd=directory, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        try:
            return process.communicate(timeout=_COMMAND_SECONDS)[0]
        except subprocess.TimeoutExpired:
            for one in (*_started_by(process.pid), process):
                with contextlib.suppress(psutil.Error, OSError):
                    one.kill()
            raise


def _started_by(pid: int) -> list[psutil.Process]:
    try:
        return list(psutil.Process(pid).children(recursive=True))
    except psutil.Error:
        return []


def this_program() -> Program:
    """``<root>/package/runtime/python/pythonw.exe`` runs this module; nothing from the environment names the folder."""
    root = Path(sys.executable).resolve().parents[3]
    program = Program(root)
    if not program.starter().is_file():
        raise DesktopError("NOT_AN_INSTALLATION")
    return program


def _digest(manifest: Path) -> str | None:
    try:
        return str(json.loads(manifest.read_text(encoding="utf-8"))["files"]["digest"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _directory_in_use(home: Path) -> str:
    try:
        current = json.loads((home / "runtime" / "current.json").read_text(encoding="utf-8"))
        return str(current.get("directory") or current["version"])
    except (OSError, ValueError, KeyError, AttributeError):
        return "-"


def update_waits(program: Program, home: Path) -> bool:
    """A new version was installed and has not failed here before."""
    relative = Path("app") / "runtime-manifest.json"
    offered = _digest(program.root / "package" / "runtime" / relative)
    try:
        current = json.loads((home / "runtime" / "current.json").read_text(encoding="utf-8"))
        active = _digest(home / "runtime" / str(current.get("directory") or current["version"]) / relative)
        refused = list(current.get("refused") or [])
    except (OSError, ValueError, KeyError, AttributeError):
        return False  # setup or the command itself says what is wrong
    return offered is not None and offered != active and offered not in refused


def first_setup(program: Program, home: Path) -> None:
    port = local_postgres.free_port(DEFAULT_PORT)
    result = program.pados(home, "init", "--managed-database", "--create-databases", "--browser-pairing", "--storage", "LIGHTWEIGHT",
                           "--api-port", str(port), "--yes")
    database = result.get("database") or {}
    if database.get("status") != "CURRENT":
        raise DesktopError(str(database.get("code") or "DATABASE_NOT_READY"))


def _has_no_earlier_version(home: Path) -> bool:
    return not (home / "runtime" / _directory_in_use(home)).is_dir()


def update(program: Program, home: Path, ask: Callable[[str], bool]) -> str | None:
    """Returns the code of an update that did not work; PADOS then goes on with the version it had."""
    try:
        try:
            program.pados(home, "update")
        except DesktopError as error:
            if error.code != "MIGRATION_CONSENT_REQUIRED":
                raise
            if not ask("update.question"):
                if _has_no_earlier_version(home):  # the data was carried to a new version
                    raise DesktopError("DATA_OF_OLDER_VERSION") from None
                return "UPDATE_POSTPONED"
            program.pados(home, "update", "--migrate")
    except DesktopError as error:
        if error.code == "UPDATE_NOT_UNDONE" or _has_no_earlier_version(home):
            raise  # there is no earlier version to go on with
        return error.code
    return None


def start(program: Program, home: Path, ask: Callable[[str], bool]) -> tuple[Address, str | None]:
    """Start PADOS: its address, and what it had to repair first. A first setup that was interrupted is finished here; later
    a missing database is an error and never replaced by an empty one, and older data is migrated only after a yes."""
    values = read_config(config_file(home))
    if not values.get(control_token.HASH_KEY):
        control_token.rotate(home)
    for _ in range(_START_TRIES):
        try:
            answer = program.pados(home, "up", "--timeout", "240")
            return Address.of(answer), "UPDATE_INTERRUPTED" if answer.get("recovered") else None
        except DesktopError as error:
            if error.code in _NEVER_FINISHED and home_marker.setup_unfinished(home):
                program.pados(home, "init", "--create-databases", "--yes")  # never migrates data that exists
            elif error.code == "MIGRATIONS_PENDING" and ask("migrate.question"):
                program.pados(home, "update", "--migrate")  # with a checked backup first
            elif error.code == "PORT_IN_USE" and _may_choose_a_port(values):
                _change_port(home)
            else:
                raise
    raise DesktopError("START_FAILED")


def _may_choose_a_port(values: Mapping[str, str]) -> bool:
    """A port in the environment is stronger than the settings, so a new one there would change nothing. Other computers know the
    address of a PADOS with a remote configuration."""
    return not any(os.environ.get(name) for name in (PORT_KEY, "PADOS_REMOTE_CONFIG")) and not values.get("PADOS_REMOTE_CONFIG")


def _change_port(home: Path) -> None:
    """Another program has the port. The person reads the new address once on the start page, and in ``pados status``."""
    values = read_config(config_file(home))  # read again: this can be the second change of one start
    old, new = int(values.get(PORT_KEY) or DEFAULT_PORT), local_postgres.free_port()
    changes = {PORT_KEY: str(new)}
    if values.get(ORIGINS_KEY):
        changes[ORIGINS_KEY] = _moved_origins(values[ORIGINS_KEY], old, new)
    update_config(home, changes)
    address_notice.remember(home, old, new)


def _moved_origins(listed: str, old: int, new: int) -> str:
    """The pages of the new address may pair in place of those of the old one. Every other origin is the choice of the person."""
    before, after = ([f"http://{host}:{port}" for host in ("127.0.0.1", "localhost")] for port in (old, new))
    origins = [origin.strip() for origin in listed.split(",") if origin.strip()]
    if not set(before) & set(origins):
        return listed
    place = min(origins.index(origin) for origin in before if origin in origins)
    others = [[origin for origin in part if origin not in (*before, *after)] for part in (origins[:place], origins[place:])]
    return ",".join([*others[0], *after, *others[1]])


def page_address(address: Address, home: Path) -> str:
    """The page with a pairing code: valid once, for five minutes, and only from this computer. The code stands after
    ``#``, so the browser does not send it with the request; the page takes it out of the address."""
    from pados.control.security import CONTROL_TOKEN_HEADER

    token = control_token.read(home)
    if not token:
        return address.page
    request = urllib.request.Request(f"{address.endpoint}/identity/v1/pairing-codes", data=b"{}", method="POST",
                                     headers={CONTROL_TOKEN_HEADER: token, "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=20) as response:
            code = str(json.loads(response.read(64 * 1024))["pairing_code"])
    except (OSError, ValueError, KeyError, TypeError):
        return address.page  # pairing is off or busy: the page itself offers the other ways
    return f"{address.page}#pair={code}"


def open_folders(home: Path) -> None:
    """Before anything uses the data: PADOS as administrator repairs folders that only administrators can open, and PADOS without
    these rights says that they are there."""
    closed = desktop_data.open_folders(home)
    if closed:
        raise DesktopError(FolderOfAdministrators.code, ", ".join(map(str, closed[:5])))


@contextlib.contextmanager
def _coded() -> Iterator[None]:
    try:
        yield
    except local_postgres.PostgresError as error:
        raise DesktopError(error.code, error.detail) from None


def _is_ours(home: Path) -> None:
    """Every entry comes through here before it reads or changes anything in the data folder."""
    with _coded():
        data_place.check(home)


def _take_place(program: Program, home: Path, confirmed: bool) -> None:
    """``confirmed``: a person has just said that the data of another place is theirs."""
    with _coded():
        if data_place.judge(home) is Place.NOT_BESIDE:
            return
        with data_place.one_at_a_time(home):  # and what the other start left is judged again
            if data_place.take_empty(home) is Place.FROM_ANOTHER and confirmed:
                carried_data.take_over(program.root, home)
            data_place.make_ready(home)


def bring_up(program: Program, home: Path, step: Step, ask: Callable[[str], bool], confirmed: bool = False,
             last: bool = False) -> tuple[Address, str | None]:
    """Everything between the click and the running program: (address, code of an update that did not work). ``last``: nothing comes after
    it, so from here on the time limit of the start program no longer ends this start, or it has ended it with the server."""
    try:
        _take_place(program, home, confirmed)
        open_folders(home)
        home_marker.claim(home)
        with store_lock(home / "state" / "desktop", timeout=_OTHER_START_SECONDS):
            problem = None
            if not config_file(home).is_file():
                step("setup")
                first_setup(program, home)
            elif update_waits(program, home):
                step("update")
                program.pados(home, "down")
                problem = update(program, home, ask)
            home_marker.register(home, program.root)
            step("start")
            address, repaired = start(program, home, ask)
            if last and not launcher_turn.take():
                raise DesktopError("ENDED_AT_THE_LIMIT")
            _tell_launcher_that_it_runs()
            return address, problem or repaired
    except StoreLockTimeout:
        raise DesktopError("ANOTHER_START_RUNS") from None


def _tell_launcher_that_it_runs() -> None:
    """From now on the time limit of PADOS.exe ends only this program, which can wait for a person, and not the healthy server
    (packages/installer/launcher/launcher.c)."""
    name = os.environ.get(_LAUNCHER_EVENT)
    if sys.platform != "win32" or not name:
        return
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenEventW.restype = ctypes.c_void_p
    event = kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, name)
    if event:
        kernel32.SetEvent(ctypes.c_void_p(event))
        kernel32.CloseHandle(ctypes.c_void_p(event))


def _person_says_it_is_theirs(home: Path, options: argparse.Namespace) -> bool:
    """Only in a window that a person sees. No option answers it, and a program that reads the result is not asked."""
    try:
        if data_place.judge(home) is not Place.FROM_ANOTHER:
            return False
    except local_postgres.PostgresError:
        return False  # the start itself says what is wrong
    if options.yes or options.json or options.quiet or not desktop_texts.ask_whose(home):
        raise DesktopError("DATA_FROM_ANOTHER_PLACE")
    return True


def _stop_file(program: Program, home: Path) -> Path:
    """The page removes an old one, but never in a folder that PADOS may not use."""
    try:
        data_place.check(home)
    except local_postgres.PostgresError as error:
        if error.code != "DATA_FROM_ANOTHER_PLACE":  # that one was confirmed
            return program.root / "none.stop"
    return desktop_data.stop_file(home)


def cmd_open(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    home = program.home()
    ask = _asker(options)
    confirmed = _person_says_it_is_theirs(home, options)
    if options.no_browser:
        address, problem = bring_up(program, home, lambda _: None, ask, confirmed)
        return {"status": "RUNNING", "address": page_address(address, home), "update_problem": problem,
                "port_changed": address_notice.unread(home, urlsplit(address.endpoint).port), "new_place": moved_home.notice(home)}
    with ProgressPage(_stop_file(program, home)) as page:
        webbrowser.open(page.address)
        try:
            address, problem = bring_up(program, home, page.step, ask, confirmed)
            moved = address_notice.unread(home, urlsplit(address.endpoint).port)
            place = moved_home.notice(home)
            page.finish(page_address(address, home), problem, moved, place)
        except (DesktopError, ConfigFileError, KeyStoreError, ValueError, OSError) as error:
            code = getattr(error, "code", type(error).__name__)
            page.fail(str(code), getattr(error, "detail", ""), str(home / "logs"))
            return {"status": "FAILED", "code": str(code)}
    if moved and page.was_seen:
        address_notice.was_shown(home)
    if place and page.was_seen:
        moved_home.was_told(home)
    return {"status": "RUNNING", "update_problem": problem}


def cmd_start(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    """At sign-in: no page and no question. Before the first setup, or with an update waiting, nothing is started."""
    home = program.home()
    _is_ours(home)
    open_folders(home)
    if not config_file(home).is_file() or update_waits(program, home):
        return {"status": "WAITS_FOR_THE_OWNER"}
    return {"status": "RUNNING", "address": bring_up(program, home, lambda _: None, lambda _: False, last=True)[0].page}


def cmd_status(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    home = program.home()
    _is_ours(home)
    if not config_file(home).is_file():
        return {"status": "NOT_SET_UP", "home": str(home)}
    try:
        answer = program.pados(home, "status")
    except DesktopError as error:
        return {"status": "FAILED", "code": error.code}
    return {"status": "RUNNING" if answer.get("running") else "STOPPED", "address": answer.get("ui") or answer.get("endpoint"),
            "version": answer.get("runtime_version"), "home": str(home), "port_changed": answer.get("port_changed")}


def cmd_stop(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    """Not under a start or an update of the launcher: it is waited for, and after a while this refuses. After a refusal PADOS runs on:
    the setup, the uninstaller and ``delete-data`` come through here, and leave everything as it was."""
    home = program.home()
    _is_ours(home)
    if home_marker.read(home) is None and not config_file(home).is_file():
        return {"status": "NOT_SET_UP"}
    desktop_data.ask_pages_to_end(home)
    try:
        with store_lock(home / "state" / "desktop", timeout=_STOP_SECONDS):
            answer = program.pados(home, "down", "--unless-in-use")
    except StoreLockTimeout:
        raise DesktopError("PADOS_BUSY") from None
    if answer.get("database") == "IN_USE":
        raise DesktopError("DATABASE_IN_USE")
    return {"status": "STOPPED"}


def _programs_that_windows_lists() -> list[Path]:
    """The folders of the programs that this account installed. Only read."""
    if sys.platform != "win32":
        return []
    import winreg

    folders: list[Path] = []
    with contextlib.suppress(FileNotFoundError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, _LIST_OF_PROGRAMS) as programs:
        for index in range(winreg.QueryInfoKey(programs)[0]):
            with contextlib.suppress(OSError), winreg.OpenKey(programs, winreg.EnumKey(programs, index)) as entry:
                folders.append(Path(str(winreg.QueryValueEx(entry, "InstallLocation")[0])))
    return folders


def _still_used(program: Program, home: Path) -> list[str]:
    """Other installations of this account that work with the same data: those that the folder names, and those that Windows lists."""
    found = {str(root): Program(root) for root in (*home_marker.others(home, program.root), *_programs_that_windows_lists())}
    return [name for name, other in found.items() if other.root != program.root and other.starter().is_file() and other.home() == home]


def _used_elsewhere(home: Path) -> bool:
    """In a terminal ``PADOS_HOME`` of this account comes before the folder that the setup wrote down: then the data is there."""
    if not os.environ.get("PADOS_HOME", "").strip():
        return False
    try:
        named = resolve_home()
    except ValueError:
        return False
    return named != home and home_marker.read(named) is not None


def cmd_delete_data(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    if not options.yes:
        raise DesktopError("CONSENT_REQUIRED")
    home = program.home()
    _is_ours(home)
    if not desktop_data.reachable(home):
        return {"status": "NOT_REACHABLE", "home": str(home)}
    if not home.exists():  # never started, or perhaps moved or renamed: then its keys, which Windows keeps, stay
        nothing = key_store.surely_has_nothing(home) and not _used_elsewhere(home)
        return {"status": "NOTHING_THERE" if nothing else "NOT_FOUND", "home": str(home)}
    empty = home.is_dir() and not any(home.iterdir())
    marked = home_marker.read(home) is not None
    others = _still_used(program, home) if marked or empty else []
    if empty and not others:
        desktop_data.forget_keys(home)  # they are not in the folder
        return {"status": "DELETED", "left": []}
    cmd_stop(program, options)  # also when the data stays: the program is removed next
    if not marked and not empty:
        return {"status": "KEPT", "code": desktop_data.NotAPadosHome.code, "home": str(home)}
    if others:
        return {"status": "KEPT", "code": "DATA_USED_BY_ANOTHER_INSTALLATION", "others": others, "home": str(home)}
    with lifecycle(home, wait=_STOP_SECONDS):
        if (home / "state" / "services.json").exists():
            raise DesktopError("PADOS_BUSY")  # started again in this moment
        earlier = carried_data.earlier_places(home)
        left = desktop_data.delete(home)
        return {"status": "DELETED_WITH_REST" if left else "DELETED", "left": left, **({"earlier_places": earlier} if earlier else {})}


COMMANDS: Mapping[str, Callable[[Program, argparse.Namespace], dict[str, Any]]] = {
    "open": cmd_open, "start": cmd_start, "status": cmd_status, "stop": cmd_stop, "delete-data": cmd_delete_data}


@contextlib.contextmanager
def _named_when_closed(program: Program) -> Iterator[None]:
    """"PermissionError" helps nobody, when a folder that only administrators can open is the reason."""
    try:
        yield
    except (PermissionError, desktop_data.PartlyDeleted):
        _is_ours(program.home())
        open_folders(program.home())
        raise


def _asker(options: argparse.Namespace) -> Callable[[str], bool]:
    if options.yes or options.json:
        return lambda _: bool(options.yes)
    return desktop_texts.ask


def _failure(command: str, error: Exception) -> dict[str, Any]:
    """An error of the system has no code of PADOS. ``delete-data`` lets one through only when it has deleted nothing."""
    code = str(getattr(error, "code", "DATA_NOT_DELETED" if command == "delete-data" and isinstance(error, OSError) else type(error).__name__))
    detail = getattr(error, "detail", "") or (Path(str(error.filename)).name if code == "DATA_NOT_DELETED" and isinstance(error, OSError) and error.filename else "")
    return {"status": "IN_USE" if code == desktop_data.DataInUse.code else "FAILED", "code": code, "detail": detail}


def _is_shown(options: argparse.Namespace, result: Mapping[str, Any]) -> bool:
    return not options.quiet and (options.command in {"status", "stop"} or options.command == "delete-data" and result.get("code") in desktop_texts.OF_DELETION)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pados.install.desktop")
    parser.add_argument("command", choices=tuple(COMMANDS))
    parser.add_argument("--json", action="store_true", help="print the result instead of showing it")
    parser.add_argument("--no-browser", action="store_true", help="open: return the address instead of opening it")
    parser.add_argument("--yes", action="store_true", help="answer yes to the question before a data migration or deletion")
    parser.add_argument("--quiet", action="store_true", help="show nothing")
    options = parser.parse_args(argv)
    try:
        program = this_program()
        with _named_when_closed(program):
            result = COMMANDS[options.command](program, options)
    except (DesktopError, ConfigFileError, KeyStoreError, LifecycleBusy, ValueError, OSError) as error:
        result = _failure(options.command, error)
    shown = _is_shown(options, result)
    if (options.json or shown) and not launcher_turn.take():
        return ENDED_AT_THE_LIMIT  # the start program gives the answer
    if options.json:
        sys.stdout.write(json.dumps(result, sort_keys=True) + "\n")
        sys.stdout.flush()  # an answer that waits for the end of this program would be lost with it
    elif shown:
        desktop_texts.show(result)
    return EXIT_CODES.get(result["status"], 0)


if __name__ == "__main__":
    raise SystemExit(main())
