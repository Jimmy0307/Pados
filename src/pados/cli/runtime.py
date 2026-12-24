# SPDX-License-Identifier: AGPL-3.0-only
"""``pados runtime``: configure, start and stop a llama.cpp server of a provider entry.

``configure`` is the only way to say which program PADOS may start. It needs a person at the terminal, because whoever
can change that entry can run a program as this account.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Literal

import typer

from pados.config import get_settings
from pados.exclusive_inference.config import ExclusiveError
from pados.exclusive_inference.model_files import model_parts
from pados.identity.person import NotConfirmed, confirmed
from pados.providers.setup import (
    NATIVE_KIND,
    ProvidersSetup,
    ProvidersSetupStore,
    SetupError,
    parse_settings,
    upsert,
)
from pados.runtime_plane.capacity import reservation_book
from pados.runtime_plane.lifecycle import LifecycleError, RuntimeLifecycle
from pados.runtime_plane.reservations import ReservationRefused

runtime_app = typer.Typer(no_args_is_help=True, help="Local model servers that PADOS starts and stops.")
ProviderArgument = Annotated[str, typer.Argument(help="The provider id.")]
_ERRORS = (LifecycleError, SetupError, ExclusiveError, NotConfirmed, ReservationRefused, OSError, ValueError)


def _show(document: Any) -> None:
    typer.echo(json.dumps(document, indent=2, ensure_ascii=False))


def _refuse(exc: Exception) -> typer.Exit:
    typer.echo(f"REFUSED {getattr(exc, 'code', 'RUNTIME_COMMAND_FAILED')}", err=True)
    return typer.Exit(1)


def configure_launch(setup: ProvidersSetup, provider_id: str, port: int, launch: dict[str, Any]) -> ProvidersSetup:
    """The provider entry with this launch section; a new entry stays disabled until somebody enables it."""
    current = setup.get(provider_id)
    if current is not None and current.kind != NATIVE_KIND:
        raise SetupError("PROVIDER_LAUNCH_ONLY_FOR_LLAMA_CPP_NATIVE")
    base = current.model_dump(mode="json") if current is not None else {
        "provider_id": provider_id, "kind": NATIVE_KIND, "display_name": provider_id}
    return upsert(setup, parse_settings({**base, "endpoint": f"http://127.0.0.1:{port}", "launch": launch,
                                         "artifact_root": str(Path(launch["model"]).parent)}))


@runtime_app.command("configure")
def runtime_configure(
    provider_id: ProviderArgument,
    executable: Annotated[Path, typer.Option("--executable", help="Full path of llama-server.")],
    model: Annotated[Path, typer.Option("--model", help="Full path of the GGUF file (the first part of a split model).")],
    port: Annotated[int, typer.Option("--port", min=1024, max=65535)],
    context: Annotated[int, typer.Option("--context", help="8192 is the window PADOS measures with.")] = 8192,
    gpu_layers: Annotated[str, typer.Option("--gpu-layers", help="A number, 'auto' or 'all'.")] = "auto",
    cpu_moe_layers: Annotated[int | None, typer.Option("--cpu-moe-layers")] = None,
    threads: Annotated[int | None, typer.Option("--threads")] = None,
    projector: Annotated[Path | None, typer.Option("--projector", help="The model's mmproj GGUF file. With it the model can see pictures.")] = None,
) -> None:
    """Let PADOS start this server for a provider. Starts nothing now."""
    layers: int | Literal["auto", "all"] | str = int(gpu_layers) if gpu_layers.isdigit() else gpu_layers
    launch = {"executable": str(executable), "model": str(model), "projector": str(projector) if projector else None, "context_tokens": context, "gpu_layers": layers,
              "cpu_moe_layers": cpu_moe_layers, "threads": threads}
    store = ProvidersSetupStore(get_settings().providers_setup_path)
    try:
        current = store.load()
        configure_launch(current, provider_id, port, launch)  # refuse before asking
        if not executable.is_file():
            raise LifecycleError("RUNTIME_NOT_FOUND")
        if projector is not None and not projector.is_file():
            raise LifecycleError("PROJECTOR_NOT_FOUND")
        parts = model_parts(model)
        _show({"provider": provider_id, "launch": launch, "port": port, "model_files": len(parts)})
        confirmed(f"Type {provider_id} to let PADOS start this program: ", provider_id)
        store.update(current.revision, lambda setup: configure_launch(setup, provider_id, port, launch))
        _show({"configured": provider_id, "next": f"pados runtime start {provider_id}"})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@runtime_app.command("start")
def runtime_start(provider_id: ProviderArgument) -> None:
    """Start the configured server and wait until it serves the configured model."""
    lifecycle = RuntimeLifecycle(get_settings())
    try:
        lifecycle.start(provider_id)
        _show(lifecycle.wait_ready(provider_id))
    except _ERRORS as exc:
        raise _refuse(exc) from None


@runtime_app.command("stop")
def runtime_stop(provider_id: ProviderArgument) -> None:
    """Stop the server that PADOS started for this provider. A server somebody else started is never stopped."""
    try:
        _show(RuntimeLifecycle(get_settings()).stop(provider_id))
    except _ERRORS as exc:
        raise _refuse(exc) from None


@runtime_app.command("status")
def runtime_status() -> None:
    """The servers PADOS can start, and who holds or waits for the GPU. Changes nothing."""
    settings = get_settings()
    lifecycle = RuntimeLifecycle(settings)
    try:
        items = ProvidersSetupStore(settings.providers_setup_path).load().providers
        _show({"runtimes": {item.provider_id: lifecycle.status(item) for item in items if item.kind == NATIVE_KIND},
               "reservations": [{"provider_id": t.provider_id, "model": t.model, "purpose": t.purpose, "state": t.state}
                                for t in reservation_book(settings).snapshot()]})
    except _ERRORS as exc:
        raise _refuse(exc) from None
