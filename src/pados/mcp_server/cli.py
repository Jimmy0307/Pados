# SPDX-License-Identifier: AGPL-3.0-only
"""``pados mcp serve`` and ``pados mcp client add|list|revoke``.

A client's token is shown once, or written to a file only this account can read. Refusals are one closed code on
standard error; ``--json`` output is ASCII.
"""
from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer

from pados.config import get_settings
from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError
from pados.extensions.terminal import JsonOption, audited, echo_json, extensions_dir, fail, person_confirms, printable
from pados.identity.fs_security import create_private_file
from pados.mcp_server.clients import DAYS_DEFAULT, READ_SCOPES, ClientStore, McpClient, Scope
from pados.mcp_server.data import ControlData, ProjectFacts
from pados.mcp_server.serve import read_token, serve, use_configuration

mcp_app = typer.Typer(no_args_is_help=True, help="Model Context Protocol: PADOS as a server, and servers PADOS may use.")
client_app = typer.Typer(no_args_is_help=True, help="Programs that may ask PADOS through MCP.")
mcp_app.add_typer(client_app, name="client")


def known_projects(project_ids: tuple[str, ...]) -> list[ProjectFacts]:
    """The named projects, or a refusal when one does not exist."""
    try:
        found = ControlData(get_settings()).projects(project_ids)
    except Exception:  # noqa: BLE001 - an invalid id or no database: a closed code, never a driver message
        raise ExtensionError("MCP_PROJECT_CHECK_FAILED") from None
    if len(found) != len(set(project_ids)):
        raise ExtensionError("MCP_PROJECT_NOT_FOUND")
    return found


@mcp_app.command("serve")
def mcp_serve(
    token_file: Annotated[Path | None, typer.Option("--token-file", help="File with the client's token (default: the "
                                                    "environment variable PADOS_MCP_TOKEN).")] = None,
    config: Annotated[Path | None, typer.Option("--config", help="Absolute path of this PADOS's .env. Needed in a "
                                                "source checkout; an installation knows its own.")] = None,
) -> None:
    """Answer one MCP client on standard input and output. Started by the client, not by hand."""
    try:
        token = read_token(token_file)
        use_configuration(config)
        serve(token)
    except ExtensionError as exc:
        fail(exc.code)


def _view(client: McpClient) -> dict[str, Any]:
    return {"name": client.name, "client_id": client.client_id, "state": client.state(datetime.now(UTC)),
            "project_ids": list(client.project_ids), "scopes": list(client.scopes),
            "max_classification": client.max_classification.value, "created_at": client.created_at.isoformat(),
            "expires_at": client.expires_at.isoformat(),
            "revoked_at": client.revoked_at.isoformat() if client.revoked_at else None}


def _hand_over(token: str, target: Path | None) -> None:
    if target is None:
        typer.echo("Token (shown once, keep it like a password):")
        typer.echo(token)
        return
    with os.fdopen(create_private_file(target), "w", encoding="ascii") as handle:
        handle.write(token + "\n")
    typer.echo(f"Token written to {target} (only this account can read it).")


@client_app.command("add")
def client_add(
    name: Annotated[str, typer.Argument(help="Lowercase letters, digits and hyphens, for example claude-code.")],
    project: Annotated[list[str], typer.Option("--project", help="A project id. Repeat for more projects.")],
    allow_drafts: Annotated[bool, typer.Option("--allow-drafts", help="May submit task drafts.")] = False,
    max_classification: Annotated[DataClassification, typer.Option(
        "--max-classification", case_sensitive=False,
        help="The highest data level this client may read and pass on.")] = DataClassification.PUBLIC,
    days: Annotated[int, typer.Option("--days", help="Days until the token ends (1 to 366).")] = DAYS_DEFAULT,
    token_file: Annotated[Path | None, typer.Option("--token-file", help="Write the token to this new file.")] = None,
) -> None:
    """Allow a program to ask PADOS. It gets a token for the named projects only."""
    scopes: tuple[Scope, ...] = (*READ_SCOPES, "drafts:write") if allow_drafts else READ_SCOPES
    store = ClientStore(extensions_dir())
    try:
        if token_file is not None and (token_file.exists() or not token_file.absolute().parent.is_dir()):
            raise ExtensionError("MCP_TOKEN_FILE_EXISTS_OR_NO_FOLDER")
        found = known_projects(tuple(project))
        typer.echo(f"{printable(name)} may read up to {max_classification.value} in: "
                   + ", ".join(printable(item.name) for item in found))
        person_confirms(name, "allow this program")
        client, token = store.add(name, tuple(item.project_id for item in found), scopes=scopes,
                                  max_classification=max_classification, days=days)
        try:
            _hand_over(token, token_file.absolute() if token_file else None)
        except OSError:
            store.revoke(name)
            raise ExtensionError("MCP_TOKEN_FILE_FAILED") from None
    except ExtensionError as exc:
        fail(exc.code)
    typer.echo(f"Client {client.name}: up to {client.max_classification.value}, until {client.expires_at.date()}, "
               f"scopes {', '.join(client.scopes)}")
    for item in found:
        readable = client.max_classification.permits(item.classification)
        typer.echo(f"  {item.project_id} {item.classification.value} "
                   f"{'readable' if readable else 'NOT readable: above the level of this client'}")
    audited("MCP_CLIENT_ADDED", {"client_id": client.client_id, "client": client.name,
            "scopes": list(client.scopes),
            "max_classification": client.max_classification.value},
            client.project_ids)


@client_app.command("list")
def client_list(json_output: JsonOption = False) -> None:
    """The allowed programs. Tokens are not stored and cannot be shown."""
    try:
        found = [_view(item) for item in ClientStore(extensions_dir()).list()]
    except ExtensionError as exc:
        fail(exc.code)
    if json_output:
        echo_json({"clients": found})
        return
    if not found:
        typer.echo("No MCP clients.")
    for item in found:
        typer.echo(f"{item['name']} {item['state']} up_to={item['max_classification']} until={item['expires_at'][:10]} "
                   f"scopes={','.join(item['scopes'])} projects={','.join(item['project_ids'])}")


@client_app.command("revoke")
def client_revoke(name: Annotated[str, typer.Argument(help="The client's name.")]) -> None:
    """End a client's access. It counts from its next call, also in a connection that is open."""
    try:
        client = ClientStore(extensions_dir()).revoke(name)
    except ExtensionError as exc:
        fail(exc.code)
    typer.echo(f"revoked {client.name}")
    audited("MCP_CLIENT_REVOKED", {"client_id": client.client_id, "client": client.name},
            client.project_ids)
