# SPDX-License-Identifier: AGPL-3.0-only
"""``pados secret``: the passwords and keys of this installation in the operating system's credential store.

A value is asked for at the terminal without showing it, or read from standard input with ``--stdin``. It is never an
argument: other programs can read a command line.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from pados.enterprise.secrets import reserved_env_name
from pados.install import control_token, credentials, local_postgres, postgres_cli
from pados.install.credentials import CredentialError
from pados.install.envfile import OS_STORE_REF, PASSWORD_REF_KEY, ConfigFileError, is_managed, read_config
from pados.install.home import config_file

secret_app = typer.Typer(no_args_is_help=True, help="Passwords and keys of this installation, kept by the operating system.")
_RESTART = "Restart PADOS so that it takes effect: pados down, then pados up."


def _fail(code: str) -> NoReturn:
    typer.echo(code, err=True)
    raise typer.Exit(code=1)


def _home() -> Path:
    home = credentials.installed_home()
    if home is None:
        _fail("INSTALLATION_REQUIRED")
    return home


def _name(given: str) -> str:
    """``database`` or the name of the environment variable that a connection names, for example ``OPENAI_API_KEY``."""
    name = given if given in {credentials.DATABASE, credentials.CONTROL_TOKEN} else credentials.ENV_PREFIX + given
    if name.startswith(credentials.ENV_PREFIX) and reserved_env_name(given):
        _fail("CREDENTIAL_NAME_RESERVED")
    try:
        return credentials.checked_name(name)
    except CredentialError as error:
        _fail(error.code)


@secret_app.command("list")
def list_command(as_json: Annotated[bool, typer.Option("--json", help="Print one JSON document.")] = False) -> None:
    """Show the names of what is stored, never a value."""
    home = _home()
    try:
        store = credentials.store_for(home)
        names = [name.removeprefix(credentials.ENV_PREFIX) for name in store.names()]
    except CredentialError as error:
        _fail(error.code)
    if as_json:
        typer.echo(json.dumps({"store": store.kind, "names": names}))
        return
    typer.echo(f"Store: {store.kind}")
    for name in names:
        note = "  (the environment variable of this name is set and is used instead)" if os.environ.get(name) else ""
        typer.echo(f"  {name}{note}")


@secret_app.command("set")
def set_command(name: Annotated[str, typer.Argument(help="The variable that a model connection names, or: database")],
                stdin: Annotated[bool, typer.Option("--stdin", help="Read one line from standard input.")] = False) -> None:
    """Store a key of a model service, or the password of your own PostgreSQL server."""
    home, stored = _home(), _name(name)
    values = read_config(config_file(home))
    if stored == credentials.CONTROL_TOKEN or (stored == credentials.DATABASE and is_managed(values)):
        _fail("GENERATED_SECRET_USE_ROTATE")
    if stdin:
        value = sys.stdin.readline().rstrip("\r\n")
    elif sys.stdin.isatty():
        value = typer.prompt("Value (it is not shown)", hide_input=True)
    else:
        _fail("TERMINAL_REQUIRED")
    try:
        kind = credentials.store_for(home)
        kind.set(stored, value)
    except CredentialError as error:
        _fail(error.code)
    typer.echo(f"Stored in {kind.kind}. {_RESTART}")
    if stored == credentials.DATABASE and values.get(PASSWORD_REF_KEY) != OS_STORE_REF:
        typer.echo(f"PADOS uses it when config/pados.env has: {PASSWORD_REF_KEY}={OS_STORE_REF}")


@secret_app.command("remove")
def remove_command(name: Annotated[str, typer.Argument(help="A name from: pados secret list")]) -> None:
    """Delete a stored key."""
    home, stored = _home(), _name(name)
    if stored == credentials.CONTROL_TOKEN or (stored == credentials.DATABASE and is_managed(read_config(config_file(home)))):
        _fail("GENERATED_SECRET_USE_ROTATE")
    try:
        removed = credentials.store_for(home).remove(stored)
    except CredentialError as error:
        _fail(error.code)
    typer.echo("Removed." if removed else "There was nothing under this name.")


def rotate_database(home: Path) -> None:
    """The server must run for it, so it is started if necessary and stopped again."""
    began = postgres_cli.run("start", home)
    if not began["managed"]:
        raise CredentialError("DATABASE_NOT_MANAGED")
    try:
        store = credentials.store_for(home)
        local_postgres.cluster(home).rotate_password(store, began["port"], store.get(credentials.DATABASE) or "")
    finally:
        if began["started"]:
            postgres_cli.run("stop", home)


@secret_app.command("rotate")
def rotate_command(name: Annotated[str, typer.Argument(help="database or control-token")]) -> None:
    """Replace a secret that PADOS made itself by a new one."""
    home = _home()
    try:
        if name == credentials.DATABASE:
            rotate_database(home)
        elif name == credentials.CONTROL_TOKEN:
            control_token.rotate(home)
        else:
            _fail("ONLY_GENERATED_SECRETS_ROTATE")
    except (CredentialError, local_postgres.PostgresError, ConfigFileError) as error:
        _fail(error.code)
    typer.echo(f"Replaced. {_RESTART}")


@secret_app.command("show-control-token")
def show_control_token_command() -> None:
    """Show the control token of this computer. Paired browsers do not need it. Other secrets are never shown."""
    if not sys.stdout.isatty():
        _fail("TERMINAL_REQUIRED")
    try:
        value = control_token.read(_home())
    except CredentialError as error:
        _fail(error.code)
    typer.echo(value or "NOT_FOUND")
