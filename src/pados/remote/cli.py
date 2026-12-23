# SPDX-License-Identifier: AGPL-3.0-only
"""``pados remote``: who may accept results, and with which device. For the person at the terminal of this computer."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from pados.config import get_settings
from pados.install.config_edit import update_config
from pados.remote import setup
from pados.remote.enrolment import EnrolmentError

remote_app = typer.Typer(no_args_is_help=True, help="Who may accept results in the Remote console, and with which device.")
CONFIG_KEY = "PADOS_REMOTE_CONFIG"
_RESTART = "Restart PADOS so that it takes effect: pados down, then pados up."


def _fail(code: str) -> NoReturn:
    typer.echo(code, err=True)
    raise typer.Exit(code=1)


def _home() -> Path:
    home = os.environ.get("PADOS_HOME", "")
    if not home or not os.environ.get("PADOS_CONFIG_FILE"):
        _fail("INSTALLATION_REQUIRED")  # a checkout keeps its own file; see docs/remote/REMOTE_OPERATIONS_V1.md
    return Path(home)


def _config_path() -> Path:
    configured = get_settings().remote_config
    if not configured:
        _fail("REMOTE_NOT_SET_UP")
    return Path(configured)


def _terminal() -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        _fail("TERMINAL_REQUIRED")


@remote_app.command("setup")
def setup_command(
    project: Annotated[list[str] | None, typer.Option("--project", help="A project id; repeat it. Default: all projects.")] = None,
    new_code: Annotated[bool, typer.Option("--new-code", help="Make a new access code; the old one stops working.")] = False,
) -> None:
    """Allow yourself to accept results in the Remote console. Run it again after you added a project."""
    _terminal()
    home, settings = _home(), get_settings()
    path = Path(settings.remote_config) if settings.remote_config else home / "config" / "remote.json"
    try:
        found = setup.projects_of(settings)
        chosen = [item for item in found if not project or item.project_id in project]
        if project and len(chosen) != len(set(project)):
            _fail("PROJECT_NOT_FOUND")
        typer.echo("You will be able to accept or reject results of:")
        for item in chosen:
            typer.echo(f"  {item.name}  ({item.project_id})")
        if not chosen:
            _fail("NO_PROJECT_YET")
        if not typer.confirm("Go on?"):
            _fail("CANCELLED")
        document = setup.read_document(path) if path.is_file() else setup.new_document(home, settings.api_port)
        changed, code = setup.with_owner(document, chosen, new_code=new_code)
        for folder in (changed["staging_root"], str(Path(changed["ledger_path"]).parent)):
            Path(folder).mkdir(parents=True, exist_ok=True, mode=0o700)
        setup.write_document(path, changed)
        if not settings.remote_config:
            update_config(home, {CONFIG_KEY: str(path)})
    except EnrolmentError as error:
        _fail(error.code)
    if code:
        typer.echo(f"\nActor:       {setup.OWNER}\nAccess code: {code}\nIt is shown only now. Keep it in your password manager.")
    typer.echo(f"\n{_RESTART}\nThen open http://localhost:{settings.api_port}/ui/remote.html, sign in, choose Actions and "
               "Register this device, and run here: pados remote confirm")


@remote_app.command("confirm")
def confirm_command() -> None:
    """Accept the approval device that you just registered in the Remote console."""
    _terminal()
    path = _config_path()
    try:
        waiting = setup.pending_of(setup.read_document(path)).waiting()
        if not waiting:
            _fail("NO_DEVICE_IS_WAITING")
        for row in waiting:
            typer.echo(f"Waiting: actor {row['actor_id']}, until {row['expires_at']}")
        typer.echo("Only accept a device that you registered yourself a moment ago.")
        done = setup.confirm(path, typer.prompt("Type the check code that the browser shows"))
    except EnrolmentError as error:
        _fail(error.code)
    typer.echo(f"Registered. {done['actor_id']} has {done['devices']} device(s). {_RESTART}")


@remote_app.command("show")
def show_command() -> None:
    """Show who may accept results and how many devices are registered."""
    try:
        document = setup.read_document(_config_path())
    except EnrolmentError as error:
        _fail(error.code)
    for row in document["actors"]:
        typer.echo(f"{row['actor_id']}: {len(row.get('projects', []))} project(s), may accept results: "
                   f"{'yes' if row.get('may_approve') else 'no'}, devices: {len(row.get('presence_credentials', []))}")


@remote_app.command("remove-devices")
def remove_devices_command() -> None:
    """Take all your approval devices out, for example after a loss. Nothing can be accepted until you register one again."""
    _terminal()
    path = _config_path()
    if not typer.confirm("Remove all approval devices of the owner?"):
        _fail("CANCELLED")
    try:
        removed = setup.remove_devices(path)
    except EnrolmentError as error:
        _fail(error.code)
    typer.echo(f"Removed {removed} device(s). {_RESTART}")
