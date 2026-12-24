# SPDX-License-Identifier: AGPL-3.0-only
"""``pados language-server``: the language servers of this computer that a work request may use.

Allowing one needs a person at the terminal. PADOS downloads and installs nothing: it copies a server the person installed, tests
it in the sandbox with a small example, and uses only that copy. Where the sandbox does not work, nothing is allowed.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from pados.config import get_settings
from pados.dev_factory.tree import project_folders
from pados.identity.person import NotConfirmed, confirmed
from pados.packs.language_servers.install import ServerNotUsable, discard, find, keep, outside_of
from pados.packs.language_servers.proof import prove
from pados.packs.language_servers.servers import SERVERS
from pados.work_kinds.contract import ToolRefused
from pados.work_kinds.language_servers import AllowedServer, language_servers
from pados.work_kinds.project_checks import CheckError

language_server_app = typer.Typer(no_args_is_help=True, help="Language servers of this computer that work requests may use. They run only in the sandbox.")
Name = Annotated[str, typer.Argument(help=f"One of: {', '.join(SERVERS)}.")]
_ERRORS = (CheckError, ServerNotUsable, ToolRefused, NotConfirmed, OSError)
_HELP = {
    "LANGUAGE_SERVER_UNKNOWN": f"PADOS knows these language servers: {', '.join(SERVERS)}.",
    "LANGUAGE_SERVER_NOT_INSTALLED": "This language server was not found on this computer. PADOS installs nothing. Install it with the command above, "
                                     "or name the folder of its npm package with --folder.",
    "LANGUAGE_SERVER_NEEDS_NODE": "This language server needs Node.js, which was not found on this computer.",
    "LANGUAGE_SERVER_TOO_OLD": "The installed version is older than PADOS needs. Update it.",
    "LANGUAGE_SERVER_PACKAGE_INVALID": "The folder does not hold this npm package, or a part of it is missing. Install it again.",
    "LANGUAGE_SERVER_PACKAGE_HAS_LINKS": "The package contains links. Install it with npm, not with pnpm or as a linked package.",
    "LANGUAGE_SERVER_LIES_IN_A_PROJECT": "The program lies in the current project folder. Use one that is installed for you, outside of projects.",
    "LANGUAGE_SERVER_FOLDER_NOT_ABSOLUTE": "Give the full path of the folder.",
    "LANGUAGE_SERVER_COPY_FAILED": "The program could not be copied.",
    "LANGUAGE_SERVER_NO_SANDBOX": "This computer cannot provide the sandbox, so the language server is not allowed. PADOS never runs one without it.",
    "LANGUAGE_SERVER_DOES_NOT_WORK": "The server ran in the sandbox but gave a wrong answer to a small example, so it is not allowed.",
    "LANGUAGE_SERVER_GAVE_NO_ANSWER": "The server gave no answer in the sandbox, so it is not allowed.",
    "LANGUAGE_SERVER_BUSY": "Another language server is running. Try again when it is over.",
    "LANGUAGE_SERVER_NOT_ALLOWED": "This language server is not allowed on this computer.",
    "A_PERSON_AT_A_TERMINAL_IS_REQUIRED": "Run this command yourself in a terminal window.",
}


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
        known = SERVERS.get(name)
        if known is None:
            raise ServerNotUsable("LANGUAGE_SERVER_UNKNOWN", name[:40])
        found = find(known, folder)
        outside_of(found, project_folders(Path.cwd()) if (Path.cwd() / ".git").exists() else ())
        copy, digest = keep(found, servers.area / "copies")
        made = AllowedServer(name=name, label=known.label, version=found.version, sha256=digest)
        try:
            prove(made, copy, servers.area)
            _show({"name": name, "version": found.version, "copied_from": str(found.package), "node": str(found.node) if found.node else None,
                   "sha256": digest, "sandbox": "tested"})
            confirmed(f"Type {name} to let work requests of your projects use this copy in the sandbox: ", name)
            servers.put(made)
        finally:
            in_use = next((servers.folder(item) for item in servers.allowed() if item.name == name), None)
            discard(servers.area / "copies", name, keeping=in_use)
        _show({"allowed": name, "next": "Choose 'Find where a name is defined and used' or 'List the problems a language server reports' in the Control Center."})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@language_server_app.command("list")
def server_list() -> None:
    """The language servers PADOS knows, and which of them are allowed."""
    try:
        allowed = {item.name: item for item in language_servers(get_settings()).allowed()}
        _show({"servers": [{"name": item.name, "reads": sorted(item.languages), "allowed": item.name in allowed,
                            **({"version": allowed[item.name].version, "sha256": allowed[item.name].sha256} if item.name in allowed else
                               {"install": item.install})} for item in SERVERS.values()]})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@language_server_app.command("remove")
def server_remove(name: Name) -> None:
    """Take a language server away, with its copy. A request that already names it is refused when it would run."""
    servers = language_servers(get_settings())
    try:
        servers.remove(name)
        discard(servers.area / "copies", name)
        _show({"removed": name})
    except _ERRORS as exc:
        raise _refuse(exc) from None
