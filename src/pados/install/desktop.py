# SPDX-License-Identifier: AGPL-3.0-only
"""The Start menu entries of the Windows installer: ``python -m pados.install.desktop open|start|status|stop|delete-data``.

``open`` does everything a person would otherwise type: the first setup, an update after a new version was installed, the
start, and pairing this computer's browser. It has no window of its own; a page in the browser shows what happens
(``pados.install.desktop_page``). It uses only the ``pados`` command that lies beside it.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.install import control_token, credentials, desktop_data, desktop_texts, local_postgres
from pados.install.config_edit import update_config
from pados.install.desktop_page import ProgressPage
from pados.install.envfile import ConfigFileError, read_config
from pados.install.home import config_file, resolve_home

RECORD = "install.txt"
PAGE = "/ui/operator.html"
DEFAULT_PORT = 8088
ORIGINS_KEY = "PADOS_IDENTITY_ALLOWED_ORIGINS"
_COMMAND_SECONDS = 5 * 3600  # a backup before an update can take long
_OTHER_START_SECONDS = 900.0
_NEVER_FINISHED = frozenset({"DATABASE_MISSING", "MIGRATIONS_PENDING"})
Step = Callable[[str], None]


class DesktopError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Program:
    """The program folder that the installer or the portable ZIP made."""

    root: Path

    def record(self) -> dict[str, str]:
        """``key=value`` lines in UTF-16, as the installer writes them. The portable ZIP has none."""
        try:
            text = (self.root / RECORD).read_text(encoding="utf-16")
        except (OSError, UnicodeError):
            return {}
        return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    def home(self) -> Path:
        named = self.record().get("home", "").strip()
        return resolve_home({**os.environ, "PADOS_HOME": named} if named else None)

    def environment(self, home: Path) -> dict[str, str]:
        """Without settings for developers and without options that would change what Node or Python load."""
        dropped = ("PADOS_CLI_DEV", "PADOS_RUNTIME_PACKAGE_DIR", "NODE_", "PYTHON")
        kept = {key: value for key, value in os.environ.items() if not key.upper().startswith(dropped)}
        return {**kept, "PADOS_HOME": str(home)}

    def pados(self, home: Path, *arguments: str) -> dict[str, Any]:
        """Run one ``pados`` command; its JSON answer, or ``DesktopError`` with the code that it gave."""
        node = self.root / "node" / ("node.exe" if os.name == "nt" else "node")
        command = [str(node), str(self.root / "cli" / "bin" / "pados.js"), *arguments, "--json", "--non-interactive"]
        try:
            done = subprocess.run(command, cwd=self.root, env=self.environment(home), stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=_COMMAND_SECONDS, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            answer = json.loads(done.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            raise DesktopError("PROGRAM_NOT_USABLE") from None
        if not isinstance(answer, dict) or answer.get("ok") is False:
            raise DesktopError(str(answer.get("code", "PROGRAM_NOT_USABLE")), str(answer.get("cause", "")))
        return answer


def this_program() -> Program:
    """``<root>/package/runtime/python/pythonw.exe`` runs this module; nothing from the environment names the folder."""
    root = Path(sys.executable).resolve().parents[3]
    if not (root / "cli" / "bin" / "pados.js").is_file():
        raise DesktopError("NOT_AN_INSTALLATION")
    return Program(root)


def _digest(manifest: Path) -> str | None:
    try:
        return str(json.loads(manifest.read_text(encoding="utf-8"))["files"]["digest"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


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


def update(program: Program, home: Path, ask: Callable[[str], bool]) -> str | None:
    """Returns the code of an update that did not work; PADOS then goes on with the version it had."""
    try:
        try:
            program.pados(home, "update")
        except DesktopError as error:
            if error.code != "MIGRATION_CONSENT_REQUIRED":
                raise
            if not ask("update.question"):
                return "UPDATE_POSTPONED"
            program.pados(home, "update", "--migrate")
    except DesktopError as error:
        if error.code == "UPDATE_NOT_UNDONE":
            raise
        return error.code
    return None


def start(program: Program, home: Path) -> str:
    """Start PADOS and return its address. A first setup that was interrupted is finished here."""
    values = read_config(config_file(home))
    if not values.get(control_token.HASH_KEY):
        control_token.rotate(home)
    for _ in range(3):
        try:
            return str(program.pados(home, "up", "--timeout", "240")["endpoint"])
        except DesktopError as error:
            if error.code in _NEVER_FINISHED:
                program.pados(home, "init", "--create-databases", "--yes")  # never migrates data that exists
            elif error.code == "PORT_IN_USE" and not values.get("PADOS_REMOTE_CONFIG"):
                _change_port(home, values)
            else:
                raise
    raise DesktopError("START_FAILED")


def _change_port(home: Path, values: Mapping[str, str]) -> None:
    """Another program has the port. The pages of the new address must be allowed to pair, too."""
    port = local_postgres.free_port()
    origins = {ORIGINS_KEY: f"http://127.0.0.1:{port},http://localhost:{port}"} if values.get(ORIGINS_KEY) else {}
    update_config(home, {"PADOS_API_PORT": str(port), **origins})


def page_address(endpoint: str, home: Path) -> str:
    """The page with a pairing code: valid once, for five minutes, and only from this computer. The code stands after
    ``#``, so the browser does not send it with the request; the page takes it out of the address."""
    from pados.control.security import CONTROL_TOKEN_HEADER

    token = control_token.read(home)
    if not token:
        return endpoint + PAGE
    request = urllib.request.Request(f"{endpoint}/identity/v1/pairing-codes", data=b"{}", method="POST",
                                     headers={CONTROL_TOKEN_HEADER: token, "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=20) as response:
            code = str(json.loads(response.read(64 * 1024))["pairing_code"])
    except (OSError, ValueError, KeyError, TypeError):
        return endpoint + PAGE  # pairing is off or busy: the page itself offers the other ways
    return f"{endpoint}{PAGE}#pair={code}"


def bring_up(program: Program, home: Path, step: Step, ask: Callable[[str], bool]) -> tuple[str, str | None]:
    """Everything between the click and the running program: (address, code of an update that did not work)."""
    try:
        with store_lock(home / "state" / "desktop", timeout=_OTHER_START_SECONDS):
            problem = None
            if not config_file(home).is_file():
                step("setup")
                first_setup(program, home)
            elif update_waits(program, home):
                step("update")
                program.pados(home, "down")
                problem = update(program, home, ask)
            step("start")
            return start(program, home), problem
    except StoreLockTimeout:
        raise DesktopError("ANOTHER_START_RUNS") from None


def cmd_open(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    home = program.home()
    ask = _asker(options)
    if options.no_browser:
        endpoint, problem = bring_up(program, home, lambda _: None, ask)
        return {"status": "RUNNING", "address": page_address(endpoint, home), "update_problem": problem}
    with ProgressPage(desktop_data.stop_file(home)) as page:
        webbrowser.open(page.address)
        try:
            endpoint, problem = bring_up(program, home, page.step, ask)
            page.finish(page_address(endpoint, home), problem)
        except (DesktopError, ConfigFileError, credentials.CredentialError, OSError) as error:
            code = getattr(error, "code", type(error).__name__)
            page.fail(str(code), getattr(error, "detail", ""), str(home / "logs"))
            return {"status": "FAILED", "code": str(code)}
    return {"status": "RUNNING", "update_problem": problem}


def cmd_start(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    """At sign-in: no page and no question. Before the first setup, or with an update waiting, nothing is started."""
    home = program.home()
    if not config_file(home).is_file() or update_waits(program, home):
        return {"status": "WAITS_FOR_THE_OWNER"}
    return {"status": "RUNNING", "address": bring_up(program, home, lambda _: None, lambda _: False)[0]}


def cmd_status(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    home = program.home()
    if not config_file(home).is_file():
        return {"status": "NOT_SET_UP", "home": str(home)}
    try:
        answer = program.pados(home, "status")
    except DesktopError as error:
        return {"status": "FAILED", "code": error.code}
    return {"status": "RUNNING" if answer.get("running") else "STOPPED", "address": answer.get("endpoint"),
            "version": answer.get("runtime_version"), "home": str(home)}


def cmd_stop(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    home = program.home()
    if not home.is_dir():
        return {"status": "NOT_SET_UP"}
    desktop_data.ask_pages_to_end(home)
    program.pados(home, "down")
    return {"status": "STOPPED"}


def cmd_delete_data(program: Program, options: argparse.Namespace) -> dict[str, Any]:
    if not options.yes:
        raise DesktopError("CONSENT_REQUIRED")
    if program.home().is_dir():
        cmd_stop(program, options)
    return {"status": "DELETED", "left": desktop_data.delete(program.home())}


COMMANDS: Mapping[str, Callable[[Program, argparse.Namespace], dict[str, Any]]] = {
    "open": cmd_open, "start": cmd_start, "status": cmd_status, "stop": cmd_stop, "delete-data": cmd_delete_data}


def _asker(options: argparse.Namespace) -> Callable[[str], bool]:
    if options.yes or options.json:
        return lambda _: bool(options.yes)
    return desktop_texts.ask


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pados.install.desktop")
    parser.add_argument("command", choices=tuple(COMMANDS))
    parser.add_argument("--json", action="store_true", help="print the result instead of showing it")
    parser.add_argument("--no-browser", action="store_true", help="open: return the address instead of opening it")
    parser.add_argument("--yes", action="store_true", help="answer yes to the question before a data migration or deletion")
    parser.add_argument("--quiet", action="store_true", help="show nothing")
    options = parser.parse_args(argv)
    try:
        result = COMMANDS[options.command](this_program(), options)
    except (DesktopError, ConfigFileError, credentials.CredentialError, ValueError, OSError) as error:
        result = {"status": "FAILED", "code": str(getattr(error, "code", type(error).__name__)), "detail": getattr(error, "detail", "")}
    if options.json:
        sys.stdout.write(json.dumps(result, sort_keys=True) + "\n")
    elif not options.quiet and options.command in {"status", "stop"}:
        desktop_texts.show(result)
    return 1 if result["status"] == "FAILED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
