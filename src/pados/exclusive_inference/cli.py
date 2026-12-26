# SPDX-License-Identifier: AGPL-3.0-only
"""``pados exclusive``: plan, run, status, restore. Local operator commands; nothing here is reachable over HTTP."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Annotated, Any

import typer

from pados.config import get_settings
from pados.connectivity.storage import atomic_write_json
from pados.exclusive_inference.config import ExclusiveConfig, ExclusiveError, load_config
from pados.exclusive_inference.control import StateStore, owner_alive
from pados.exclusive_inference.evaluate import evaluate, llama_server_call, ollama_call
from pados.exclusive_inference.live import LARGE, SMALL, config_file, evaluation_file, session_store
from pados.exclusive_inference.model_files import manifest_digest, model_parts
from pados.exclusive_inference.placement import NO_DEVICE, PROCESSOR_ONLY, Placement
from pados.exclusive_inference.placement_text import MEANING_OF_REFUSAL, NOT_ASKED, explain, status_word
from pados.exclusive_inference.session import NEEDS_THE_CARD, ExclusiveSession, ask_server, measure, plan, recover
from pados.runtime_plane.book_repair import MEANINGS
from pados.runtime_plane.capacity import session_claim, session_obstacle
from pados.runtime_plane.reservations import STORE_UNREADABLE

exclusive_app = typer.Typer(no_args_is_help=True, help="Exclusive Inference Mode for one large local model.")
_MEANINGS = {"MEASUREMENT_HOLDS_GPU": (
    "A model is being measured and holds the GPU alone. It is not stopped. Wait until it ends, or cancel it, then try again.",
    "目前正在量測模型並獨占 GPU，系統不會中止它。請等它結束或先取消量測，然後再試。"),
    STORE_UNREADABLE: MEANINGS[STORE_UNREADABLE], NEEDS_THE_CARD: MEANING_OF_REFUSAL}
ConfigOption = Annotated[Path | None, typer.Option(
    "--config", help="Exclusive inference configuration (JSON). Default: exclusive-inference/config.json in PADOS_HOME.")]


def _store() -> StateStore:
    return session_store()


def _config(named: Path | None) -> ExclusiveConfig:
    return load_config(named or config_file())


def _show(document: dict[str, Any]) -> None:
    typer.echo(json.dumps(document, indent=2, ensure_ascii=False))


def _say(found: Placement) -> None:
    for line in explain(found):
        typer.echo(line, err=True)


def _refuse(exc: ExclusiveError) -> typer.Exit:
    typer.echo(f"REFUSED {exc.code}", err=True)
    for line in _MEANINGS.get(exc.code, ()):
        typer.echo(line, err=True)
    return typer.Exit(1)


@exclusive_app.command("plan")
def exclusive_plan(
    config: ConfigOption = None,
    ask: Annotated[bool, typer.Option("--ask-server", help="Also START the configured server program for a moment, without a "
                                      "model, and ask which graphics cards it sees.")] = False,
) -> None:
    """Show what would be paused and whether the model can start. Pauses, loads and starts nothing.

    With --ask-server it starts the program that the configuration names. Look at the configuration first."""
    try:
        chosen, store = _config(config), _store()
        if ask:
            ask_server(chosen, store)
        found = plan(chosen, store, obstacle=session_obstacle(get_settings()))
        _show(found.as_dict())
        if chosen.runtime.gpu_layers != 0 and found.devices.names == ():
            _say(Placement(PROCESSOR_ONLY, NO_DEVICE))
        elif chosen.runtime.gpu_layers != 0 and found.devices.names is None:
            for line in NOT_ASKED:
                typer.echo(line, err=True)
    except ExclusiveError as exc:
        raise _refuse(exc) from None


@exclusive_app.command("identity")
def exclusive_identity(config: ConfigOption = None) -> None:
    """Hash every part of the model and print its manifest digest, for 'expected_manifest_digest'. Reads all bytes."""
    try:
        runtime = _config(config).runtime
        model = Path(runtime.model)
        parts = model_parts(model)
        _show({"parts": [part.name for part in parts], "projector": runtime.projector and Path(runtime.projector).name,
               "manifest_digest": manifest_digest(model, runtime.projector)})
    except ExclusiveError as exc:
        raise _refuse(exc) from None


@exclusive_app.command("run")
def exclusive_run(
    approve: Annotated[str, typer.Option("--approve", help="The plan_id you reviewed with 'exclusive plan'.")],
    config: ConfigOption = None,
    probe_only: Annotated[bool, typer.Option("--probe-only", help="Measure one generation, then restore.")] = False,
    evaluation: Annotated[Path | None, typer.Option("--evaluate", help="Also run the quality tasks; write the result here.")] = None,
) -> None:
    """Pause the approved programs, run the model until Ctrl+C, then put everything back."""
    try:
        session = ExclusiveSession(_config(config), _store(), approved_plan_id=approve,
                                   claim=session_claim(get_settings()))
        with session as running:
            session.receipt["measurement"] = measure(running)
            if evaluation is not None:
                measured = evaluate(Path(running.model_path).stem, llama_server_call(running.endpoint))
                atomic_write_json(evaluation, measured)
                atomic_write_json(evaluation_file(LARGE), measured)  # what the model suggestion reads
            if not probe_only:
                planned = session.config.runtime.gpu_layers != 0
                _show({"status": status_word(running.placement, planned_for_card=planned),
                       "placement": running.placement.as_dict(), "endpoint": running.endpoint, "ready_seconds": running.ready_seconds,
                       "measurement": session.receipt["measurement"], "stop": "Ctrl+C"})
                _say(running.placement)
                try:
                    while session.alive():
                        time.sleep(1.0)
                except KeyboardInterrupt:
                    pass
        _show(session.receipt)
        if probe_only:
            _say(running.placement)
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
    atomic_write_json(evaluation_file(SMALL), result)  # what the model suggestion reads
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
