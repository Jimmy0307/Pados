# SPDX-License-Identifier: AGPL-3.0-only
"""``pados secret``: the password of the database and the control token of this installation, in the key store of the system.

Keys of model services are not here: ``pados provider-key``. A value is asked for at the terminal without showing it, or read
from standard input with ``--stdin``. It is never an argument: other programs can read a command line.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from pados.enterprise.key_store import CONTROL_TOKEN, DATABASE, InstallationSecrets, KeyStoreError
from pados.install import control_token, local_postgres, postgres_cli
from pados.install.envfile import OS_STORE_REF, PASSWORD_REF_KEY, ConfigFileError, is_managed, read_config
from pados.install.home import HomeError, config_file, installed_home

secret_app = typer.Typer(no_args_is_help=True, help="The database password and the control token of this installation.")
_RESTART = "Restart PADOS so that it takes effect: pados down, then pados up."
_ELSEWHERE = "Keys of model services: pados provider-key set NAME --for ADDRESS"


def _fail(code: str, advice: str = "") -> NoReturn:
    typer.echo(f"{code}\n{advice}" if advice else code, err=True)
    raise typer.Exit(code=1)


def _home() -> Path:
    try:
        home = installed_home()
    except HomeError as error:
        _fail(error.code)
    if home is None:
        _fail("INSTALLATION_REQUIRED")
    return home


@secret_app.command("set")
def set_command(name: Annotated[str, typer.Argument(help="database")],
                stdin: Annotated[bool, typer.Option("--stdin", help="Read one line from standard input.")] = False) -> None:
    """Store the password of your own PostgreSQL server."""
    if name not in {DATABASE, CONTROL_TOKEN}:
        _fail("ONLY_THE_DATABASE_PASSWORD_CAN_BE_SET", _ELSEWHERE)
    home = _home()
    try:
        values = read_config(config_file(home))
    except ConfigFileError as error:
        _fail(error.code)
    if name == CONTROL_TOKEN or is_managed(values):
        _fail("GENERATED_SECRET_USE_ROTATE")
    if stdin:
        value = sys.stdin.readline().rstrip("\r\n")
    elif sys.stdin.isatty():
        value = typer.prompt("Value (it is not shown)", hide_input=True)
    else:
        _fail("TERMINAL_REQUIRED")
    try:
        store = InstallationSecrets(home)
        store.set(DATABASE, value)
    except KeyStoreError as error:
        _fail(error.code)
    typer.echo(f"Stored in {store.kind}. {_RESTART}")
    if values.get(PASSWORD_REF_KEY) != OS_STORE_REF:
        typer.echo(f"PADOS uses it when config/pados.env has: {PASSWORD_REF_KEY}={OS_STORE_REF}")


def rotate_database(home: Path) -> None:
    """The server must run for it, so it is started if necessary and stopped again."""
    began = postgres_cli.run("start", home, os.getpid())
    if not began["managed"]:
        raise local_postgres.PostgresError("DATABASE_NOT_MANAGED")
    try:
        store = InstallationSecrets(home)
        local_postgres.cluster(home).rotate_password(store, began["port"], store.get(DATABASE) or "")
    finally:
        postgres_cli.run("stop", home, os.getpid())


@secret_app.command("rotate")
def rotate_command(name: Annotated[str, typer.Argument(help="database or control-token")]) -> None:
    """Replace a secret that PADOS made itself by a new one."""
    if name not in {DATABASE, CONTROL_TOKEN}:
        _fail("ONLY_GENERATED_SECRETS_ROTATE", "Keys of model services: pados provider-key rotate NAME")
    home = _home()
    try:
        if name == DATABASE:
            rotate_database(home)
        else:
            control_token.rotate(home)
    except (KeyStoreError, local_postgres.PostgresError, ConfigFileError) as error:
        _fail(error.code)
    typer.echo(f"Replaced. {_RESTART}")


@secret_app.command("show-control-token")
def show_control_token_command() -> None:
    """Show the control token of this computer. Paired browsers do not need it. Other secrets are never shown."""
    if not sys.stdout.isatty():
        _fail("TERMINAL_REQUIRED")
    try:
        value = control_token.read(_home())
    except KeyStoreError as error:
        _fail(error.code)
    typer.echo(value or "NOT_FOUND")
