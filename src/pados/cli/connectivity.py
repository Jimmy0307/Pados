# SPDX-License-Identifier: AGPL-3.0-only
"""``pados connectivity``: write and read the file that tells PADOS how to notice a missing network connection.

Without it PADOS does not test the connection. The address to test is always named by the person: PADOS contacts nothing
on its own.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from pados.config import get_settings
from pados.connectivity.config import (
    ConnectivityConfig,
    ConnectivityConfigError,
    ConnectivityMode,
    connectivity_visibility,
)
from pados.connectivity.storage import atomic_write_json
from pados.install.home import CONNECTIVITY, optional_file

connectivity_app = typer.Typer(no_args_is_help=True, help="How PADOS notices that the network is away. Optional.")
_FILE = "PADOS_CONNECTIVITY_CONFIG"


def _path() -> Path:
    return Path(get_settings().connectivity_config or optional_file(CONNECTIVITY))


def _endpoint(value: str) -> dict[str, Any]:
    host, _, port = value.rpartition(":")
    if not port.isdigit():
        raise ConnectivityConfigError("ADDRESS_NEEDS_A_PORT")
    return {"host": host.strip("[]"), "port": int(port)}


def _document(path: Path, wan: str, overlay: str | None, mode: ConnectivityMode, interval: int | None) -> dict[str, Any]:
    return {"mode": mode.value, "wan_probe": _endpoint(wan), **({"overlay_probe": _endpoint(overlay)} if overlay else {}),
            "snapshot_path": str(path.with_name("connectivity-state.json")),
            "history_path": str(path.with_name("connectivity-history.json")),
            "background_probe": {"enabled": interval is not None, **({"interval_seconds": interval, "max_backoff_seconds": max(600, interval)} if interval else {})}}


@connectivity_app.command("configure")
def connectivity_configure(
    wan: Annotated[str, typer.Option("--wan", help="A public address to test, as IP:PORT. PADOS opens a connection and sends nothing.")],
    overlay: Annotated[str | None, typer.Option("--overlay", help="Another computer of your private network, as IP:PORT.")] = None,
    mode: Annotated[ConnectivityMode, typer.Option("--mode")] = ConnectivityMode.INTERMITTENT_WAN_HOME_BASE,
    every: Annotated[int | None, typer.Option("--every", min=5, max=3600, help="Test again after this many seconds while PADOS runs.")] = None,
    replace: Annotated[bool, typer.Option("--replace", help="Replace the file that is there.")] = False,
) -> None:
    """Write the connectivity file. Nothing is contacted now."""
    path = _path().absolute()
    if path.exists() and not replace:
        typer.echo(f"REFUSED CONNECTIVITY_ALREADY_CONFIGURED\nThe file is there: {path}\nTo write a new one, add --replace.", err=True)
        raise typer.Exit(1)
    try:
        document = _document(path, wan, overlay, mode, every)
        ConnectivityConfig.parse(document)
    except (ConnectivityConfigError, ValueError) as exc:
        typer.echo(f"REFUSED CONNECTIVITY_CONFIG_INVALID ({getattr(exc, 'reason', '') or exc})\n"
                   "Give an IP address and a port, for example --wan 192.0.2.10:443 (an address of your own choice).", err=True)
        raise typer.Exit(1) from None
    atomic_write_json(path, document)
    typer.echo(json.dumps({"written": str(path), "next": "Restart PADOS. In a checkout, also set "
                           f"{_FILE} to this file."}, indent=2, ensure_ascii=False))


@connectivity_app.command("show")
def connectivity_show() -> None:
    """The file in use and the last observation. Nothing is contacted."""
    path = _path()
    if not path.is_file():
        typer.echo(json.dumps({"status": "CONNECTIVITY_NOT_CONFIGURED", "file": str(path), "meaning": "PADOS does not test the network. "
                               "Work that needs no network is not affected.",
                               "to_configure": "pados connectivity configure --wan IP:PORT"}, indent=2))
        return
    typer.echo(json.dumps({"file": str(path), **connectivity_visibility(str(path))}, indent=2, sort_keys=True, default=str))
