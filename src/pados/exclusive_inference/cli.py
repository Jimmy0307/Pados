# SPDX-License-Identifier: AGPL-3.0-only
"""``pados exclusive``: plan, run, status, restore. Local operator commands; nothing here is reachable over HTTP."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Annotated, Any

import typer

from pados.connectivity.storage import atomic_write_json
from pados.exclusive_inference.config import ExclusiveError, load_config
from pados.exclusive_inference.control import StateStore, owner_alive
from pados.exclusive_inference.evaluate import evaluate, llama_server_call, ollama_call
from pados.exclusive_inference.model_files import manifest_digest, model_parts
from pados.exclusive_inference.session import ExclusiveSession, measure, plan, recover
from pados.install.home import resolve_home

exclusive_app = typer.Typer(no_args_is_help=True, help="Exclusive Inference Mode for one large local model.")
ConfigOption = Annotated[Path, typer.Option("--config", help="Exclusive inference configuration (JSON).")]


def _store() -> StateStore:
    return StateStore(resolve_home(os.environ) / "exclusive-inference")


def _show(document: dict[str, Any]) -> None:
    typer.echo(json.dumps(document, indent=2, ensure_ascii=False))


def _refuse(exc: ExclusiveError) -> typer.Exit:
    typer.echo(f"REFUSED {exc.code}", err=True)
    return typer.Exit(1)


@exclusive_app.command("plan")
def exclusive_plan(config: ConfigOption) -> None:
    """Show what would be paused and whether the model can start. Changes nothing."""
    try:
        _show(plan(load_config(config), _store()).as_dict())
    except ExclusiveError as exc:
        raise _refuse(exc) from None


@exclusive_app.command("identity")
def exclusive_identity(config: ConfigOption) -> None:
    """Hash every part of the model and print its manifest digest, for 'expected_manifest_digest'. Reads all bytes."""
    try:
        model = Path(load_config(config).runtime.model)
        parts = model_parts(model)
        _show({"parts": [part.name for part in parts], "manifest_digest": manifest_digest(model)})
    except ExclusiveError as exc:
        raise _refuse(exc) from None


@exclusive_app.command("run")
def exclusive_run(
    config: ConfigOption,
    approve: Annotated[str, typer.Option("--approve", help="The plan_id you reviewed with 'exclusive plan'.")],
    probe_only: Annotated[bool, typer.Option("--probe-only", help="Measure one generation, then restore.")] = False,
    evaluation: Annotated[Path | None, typer.Option("--evaluate", help="Also run the quality tasks; write the result here.")] = None,
) -> None:
    """Pause the approved programs, run the model until Ctrl+C, then put everything back."""
    try:
        session = ExclusiveSession(load_config(config), _store(), approved_plan_id=approve)
        with session as running:
            session.receipt["measurement"] = measure(running)
            if evaluation is not None:
                atomic_write_json(evaluation, evaluate(Path(running.model_path).stem, llama_server_call(running.endpoint)))
            if not probe_only:
                _show({"status": "READY", "endpoint": running.endpoint, "ready_seconds": running.ready_seconds,
                       "measurement": session.receipt["measurement"], "stop": "Ctrl+C"})
                try:
                    while session.alive():
                        time.sleep(1.0)
                except KeyboardInterrupt:
                    pass
        _show(session.receipt)
        if not session.receipt["restored"]:
            raise typer.Exit(2)
    except ExclusiveError as exc:
        raise _refuse(exc) from None


@exclusive_app.command("evaluate-ollama")
def exclusive_evaluate_ollama(
    model: Annotated[str, typer.Option("--model", help="A model the local Ollama already has.")],
    out: Annotated[Path, typer.Option("--out", help="Where the evaluation is written.")],
    endpoint: Annotated[str, typer.Option("--endpoint", help="Loopback Ollama endpoint.")] = "http://127.0.0.1:11434",
) -> None:
    """Run the same quality tasks on a small model served by Ollama, for comparison."""
    result = evaluate(model, ollama_call(endpoint, model))
    atomic_write_json(out, result)
    _show({key: value for key, value in result.items() if key != "tasks"})


@exclusive_app.command("status")
def exclusive_status() -> None:
    """The recorded session, if any."""
    try:
        state = _store().load()
        _show({"status": "IDLE"} if state is None else
              {"status": "RUNNING" if owner_alive(state) else "NEEDS_RESTORE", **state.as_dict()})
    except ExclusiveError as exc:
        raise _refuse(exc) from None


@exclusive_app.command("restore")
def exclusive_restore(force: Annotated[bool, typer.Option("--force", help="Also end a session that still runs.")] = False) -> None:
    """Resume what an interrupted session paused and stop the server it started."""
    try:
        result = recover(_store(), force=force)
    except ExclusiveError as exc:
        raise _refuse(exc) from None
    _show(result)
    if result["status"] == "RESTORE_INCOMPLETE":
        raise typer.Exit(2)
