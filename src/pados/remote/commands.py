# SPDX-License-Identifier: AGPL-3.0-only
"""``pados remote init|serve|status``: set the Remote console up, start its listener and say how it stands."""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer

from pados.acceptance_keys.registry import KeyRegistry
from pados.acceptance_keys.service import OWNER
from pados.config import Settings, get_settings
from pados.identity.errors import IdentityError
from pados.identity.person import NotConfirmed, confirmed
from pados.remote import own_config
from pados.remote.config import DEFAULT_PORT, RemoteConfig
from pados.remote.deployment import check_remote_deployment

remote_app = typer.Typer(no_args_is_help=True, help="The Remote console: open PADOS from another device of yours.")
_GO_ON = "yes"


def _fail(code: str) -> NoReturn:
    message = own_config.MESSAGES.get(code)
    typer.echo(f"{code}: {message}" if message else code, err=True)
    raise typer.Exit(code=1)


def _config_path(settings: Settings) -> Path:
    return Path(settings.remote_config) if settings.remote_config \
        else own_config.remote_directory(settings) / own_config.CONFIG_NAME


def _chosen(settings: Settings, wanted: list[str] | None) -> tuple[tuple[str, str], ...]:
    known = own_config.project_ids(settings)
    if wanted and set(wanted) - {item[0] for item in known}:
        raise own_config.RemoteSetupError("PROJECT_NOT_FOUND")
    chosen = tuple(item for item in known if not wanted or item[0] in wanted)
    if not chosen:
        raise own_config.RemoteSetupError("NO_PROJECT_YET")
    return chosen


@remote_app.command("init")
def remote_init(
    address: Annotated[str, typer.Option("--address", help="The address to listen on. Only this computer by default.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1, max=65535)] = DEFAULT_PORT,
    origin: Annotated[str | None, typer.Option(
        "--origin", help="The https address under which your other device opens the console.")] = None,
    project: Annotated[list[str] | None, typer.Option("--project", help="A project id; repeat it. Default: all.")] = None,
    new_code: Annotated[bool, typer.Option("--new-code", help="Make a new access code; the old one stops working.")] = False,
) -> None:
    """Write the configuration. Run it again to change the address or after you added a project."""
    settings = get_settings()
    path = _config_path(settings)
    try:
        place = own_config.place_for(address, port, origin, settings.api_port)
        projects = _chosen(settings, project)
        before = own_config.read_document(path) if path.is_file() else None
        typer.echo(f"Listens on:  {place.address} port {place.port}")
        typer.echo(f"Opened at:   {place.console}")
        typer.echo("Projects:    " + ", ".join(name for _id, name in projects))
        confirmed(f"Type {_GO_ON} to write this: ", _GO_ON)
        document, code = own_config.document_for(own_config.remote_directory(settings), before, place,
                                                 [item[0] for item in projects], new_code=new_code)
        own_config.write_document(path, document)
    except (own_config.RemoteSetupError, NotConfirmed) as exc:
        _fail(exc.code)
    except OSError:
        _fail("REMOTE_CONFIG_NOT_WRITTEN")
    if code:
        typer.echo(f"\nActor:       {OWNER}\nAccess code: {code}\nIt is shown only now. Keep it in your password manager.")
    if not settings.remote_config and not os.environ.get("PADOS_CONFIG_FILE"):
        typer.echo(f"\nThis is not an installation, so add this line to your .env:\nPADOS_REMOTE_CONFIG={path}")
    typer.echo("\nStart the console with: pados remote serve")


@remote_app.command("serve")
def remote_serve(port: Annotated[int | None, typer.Option("--port", min=1, max=65535)] = None) -> None:
    """Run the listener in this window until you press Ctrl+C."""
    from pados.remote.serve import LaunchRefused, serve

    settings = get_settings()
    if not settings.remote_config:
        _fail("REMOTE_NOT_SET_UP: run `pados remote init` first.")
    try:
        config = RemoteConfig.load(settings.remote_config)
        typer.echo(f"Remote console: listening on {config.bind_host} port {port or config.port}. Ctrl+C stops it.")
        serve(port=port or config.port, app_factory=console_app)
    except LaunchRefused as exc:
        _fail(exc.code)
    except (ValueError, TypeError, KeyError):
        _fail("REMOTE_CONFIG_INVALID")
    except OSError:
        _fail("REMOTE_ADDRESS_NOT_AVAILABLE: another program uses this port, or the address is not of this computer.")


def console_app() -> Any:
    """``/remote/v1`` and the files of the Remote console. The Control Center's own pages are not offered here."""
    from starlette.exceptions import HTTPException
    from starlette.responses import Response
    from starlette.staticfiles import StaticFiles
    from starlette.types import Scope

    from pados.install.serve import UI_MOUNT, ui_directory
    from pados.remote.app import create_remote_app

    class ConsoleFiles(StaticFiles):
        async def get_response(self, path: str, scope: Scope) -> Response:
            if ".htm" in path.lower() and path != "remote.html":
                raise HTTPException(status_code=404)
            return await super().get_response(path, scope)

    app = create_remote_app()
    ui = ui_directory()
    if ui is not None:
        app.mount(UI_MOUNT, ConsoleFiles(directory=ui), name="pados-remote-ui")
    return app


def _answers(host: str, port: int) -> bool:
    """Whether the Remote console answers there: it refuses a request without a sign-in, and nothing else does so."""
    import httpx

    name = f"[{host}]" if ":" in host else host
    try:
        with socket.create_connection((host, port), timeout=1.0):
            pass
        reply = httpx.get(f"http://{name}:{port}/remote/v1/health", timeout=3.0, trust_env=False)
        return reply.status_code in {401, 429, 503}
    except (OSError, httpx.HTTPError):
        return False


def remote_state(settings: Settings) -> dict[str, Any]:
    if not settings.remote_config:
        return {"state": "NOT_SET_UP", "next": "pados remote init"}
    try:
        config = RemoteConfig.load(settings.remote_config)
    except (OSError, ValueError, TypeError, KeyError):
        return {"state": "CONFIGURATION_INVALID", "next": "pados remote init"}
    check = check_remote_deployment(settings, remote_bind_host=config.bind_host)
    try:
        keys: int | str = len(KeyRegistry.at(settings.identity_store_dir).active(OWNER, config.presence_rp_id or ""))
    except IdentityError as exc:
        keys = exc.code
    running = check.ok and _answers(config.bind_host, config.port)
    return {"state": "BLOCKED" if not check.ok else "RUNNING" if running else "STOPPED", "problems": list(check.violations),
            "address": config.bind_host, "port": config.port, "origins": list(config.presence_origins),
            "key_name": config.presence_rp_id, "keys": keys,
            "projects": sorted({item for actor in config.registry.actors() for item in actor.projects}),
            **({} if running or not check.ok else {"next": "pados remote serve"})}


@remote_app.command("status")
def remote_status(json_output: Annotated[bool, typer.Option("--json", help="Print one JSON document.")] = False) -> None:
    """Whether the console is set up, allowed and running, and how many keys it accepts."""
    state = remote_state(get_settings())
    if json_output:
        typer.echo(json.dumps(state, indent=2))
        return
    for name, value in state.items():
        typer.echo(f"{name + ':':<10} {', '.join(map(str, value)) if isinstance(value, list) else value}")
