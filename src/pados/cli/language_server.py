# SPDX-License-Identifier: AGPL-3.0-only
"""``pados language-server``: the language servers of this computer that a work request may use.

Allowing one needs a person at the terminal. PADOS downloads and installs nothing: it copies a server the person installed, tests
it in the sandbox with a small example, and uses only that copy. Where the sandbox does not work, nothing is allowed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Any

import typer

from pados.config import get_settings
from pados.dev_factory.sandbox.workplace import LEFTOVER_HELP
from pados.dev_factory.tree import project_folders
from pados.identity.person import NotConfirmed, at_terminal, confirmed
from pados.work_kinds.contract import ToolRefused
from pados.work_kinds.language_servers import ServerNotUsable, ServerSource, language_servers
from pados.work_kinds.project_checks import CheckError
from pados.work_kinds.registry import language_server_source

language_server_app = typer.Typer(no_args_is_help=True, help="Language servers of this computer that work requests may use. They run only in the sandbox.")
Name = Annotated[str, typer.Argument(help="A name that 'pados language-server list' shows.")]
_ERRORS = (CheckError, ServerNotUsable, ToolRefused, NotConfirmed, OSError)
_HELP = {
    "LANGUAGE_SERVER_UNKNOWN": "PADOS does not know this language server. 'pados language-server list' shows the ones it knows.",
    "LANGUAGE_SERVER_PACK_MISSING": "This installation of PADOS has no pack that works with language servers.",
    "LANGUAGE_SERVER_NOT_INSTALLED": "This language server was not found on this computer. PADOS installs nothing. Install it with the command above, "
                                     "or name the folder of its npm package with --folder.",
    "LANGUAGE_SERVER_NEEDS_NODE": "This language server needs Node.js, which was not found on this computer.",
    "LANGUAGE_SERVER_TOO_OLD": "The installed version is older than PADOS needs. Update it.",
    "LANGUAGE_SERVER_PACKAGE_INVALID": "The folder does not hold this npm package, or a part of it is missing. Install it again.",
    "LANGUAGE_SERVER_PACKAGE_HAS_LINKS": "The package contains links. Install it with npm, not with pnpm or as a linked package.",
    "LANGUAGE_SERVER_LIES_IN_A_PROJECT": "The program lies in the current project folder. Use one that is installed for you, outside of projects, or type the command in a folder outside of the checkout.",
    "LANGUAGE_SERVER_FOLDER_NOT_ABSOLUTE": "Give the full path of the folder.",
    "LANGUAGE_SERVER_COPY_FAILED": "The program could not be copied.",
    "LANGUAGE_SERVER_NO_SANDBOX": "This computer cannot provide the sandbox, so the language server is not allowed. PADOS never runs one without it.",
    "LANGUAGE_SERVER_DOES_NOT_WORK": "The server ran in the sandbox but gave a wrong answer to a small example, so it is not allowed.",
    "LANGUAGE_SERVER_GAVE_NO_ANSWER": "The server gave no answer in the sandbox, so it is not allowed.",
    "LANGUAGE_SERVER_TOO_MANY_PROGRAMS": "The system refused the server another program or thread, so it is not allowed. The number is what the sandbox allows at a time; on Linux each thread counts.",
    "LANGUAGE_SERVER_BUSY": "Another language server is running. Try again when it is over.",
    "LANGUAGE_SERVER_LEFTOVER_STAYS": "Many folders of earlier runs cannot be removed. The first is named above. " + LEFTOVER_HELP,
    "LANGUAGE_SERVER_NOT_ALLOWED": "This language server is not allowed on this computer.",
    "A_PERSON_AT_A_TERMINAL_IS_REQUIRED": "Run this command yourself in a terminal window.",
}


def _source() -> ServerSource:
    if (found := language_server_source()) is None:
        raise ServerNotUsable("LANGUAGE_SERVER_PACK_MISSING")
    return found


def _this_checkout() -> tuple[Path, ...]:
    """The checkout the current folder lies in, from whichever folder of it the command was typed."""
    here = Path.cwd().resolve()
    top = next((folder for folder in (here, *here.parents) if os.path.lexists(folder / ".git")), None)
    return project_folders(top) if top else ()


def _show(document: Any) -> None:
    typer.echo(json.dumps(document, indent=2, ensure_ascii=False))


def _refuse(exc: Exception) -> typer.Exit:
    code = getattr(exc, "code", "LANGUAGE_SERVER_FAILED")
    detail = getattr(exc, "detail", "") or getattr(exc, "where", "")
    typer.echo(f"REFUSED {code}" + (f" ({detail})" if detail else ""), err=True)
    if code in _HELP:
        typer.echo(_HELP[code], err=True)
    return typer.Exit(1)


@language_server_app.command("allow")
def server_allow(
    name: Name,
    folder: Annotated[Path | None, typer.Option("--folder", help="Full path of the npm package, when it is not found by itself.")] = None,
) -> None:
    """Copy an installed language server, test the copy in the sandbox, and let work requests use it."""
    servers = language_servers(get_settings())
    try:
        source = _source()
        if not at_terminal():  # before anything is copied or runs
            raise NotConfirmed("A_PERSON_AT_A_TERMINAL_IS_REQUIRED")
        found = source.copy(name, folder, servers.area / "copies", _this_checkout())
        try:
            source.prove(found.server, found.place, servers.area)
            _show({"name": name, "version": found.server.version, "copied_from": str(found.package), "node": str(found.node) if found.node else None,
                   "sha256": found.server.sha256, "sandbox": "tested"})
            confirmed(f"Type {name} to let work requests of your projects use this copy in the sandbox: ", name)
            servers.put(found.server)
        finally:
            in_use = next((servers.folder(item) for item in servers.allowed() if item.name == name), None)
            source.discard(servers.area / "copies", name, keeping=in_use)
        _show({"allowed": name, "next": "Choose 'Find where a name is defined and used' or 'List the problems a language server reports' in the Control Center."})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@language_server_app.command("list")
def server_list() -> None:
    """The language servers PADOS knows, and which of them are allowed."""
    try:
        allowed = {item.name: item for item in language_servers(get_settings()).allowed()}
        _show({"servers": [{"name": item.name, "reads": item.reads, "allowed": item.name in allowed,
                            **({"version": allowed[item.name].version, "sha256": allowed[item.name].sha256} if item.name in allowed else
                               {"install": item.install})} for item in _source().known()]})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@language_server_app.command("remove")
def server_remove(name: Name) -> None:
    """Take a language server away, with its copy. A request that already names it is refused when it would run."""
    servers = language_servers(get_settings())
    try:
        servers.remove(name)
        _source().discard(servers.area / "copies", name)
        _show({"removed": name})
    except _ERRORS as exc:
        raise _refuse(exc) from None
