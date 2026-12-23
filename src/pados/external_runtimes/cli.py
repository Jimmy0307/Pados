# SPDX-License-Identifier: AGPL-3.0-only
"""``pados external``: turn on, check and use REA and OpenMAIC. PADOS installs neither."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer

from pados.enterprise.classification import DataClassification
from pados.extensions.store import ExtensionError
from pados.extensions.terminal import (
    JsonOption,
    audited,
    echo_json,
    extensions_dir,
    person_confirms,
    printable,
    refusals,
)
from pados.external_runtimes.config import NAMES, OpenMaicRuntime, ReaRuntime, RuntimeName, Runtimes, configured
from pados.external_runtimes.providers import EVIDENCE, ExternalRuntimes
from pados.mcp_server.cli import known_projects

external_app = typer.Typer(no_args_is_help=True, help="Optional external runtimes: REA and OpenMAIC. Tested against "
                                                      "local stand-ins only.")
Projects = Annotated[list[str], typer.Option("--project", help="A project that may use it. Repeat.")]
Project = Annotated[str, typer.Option("--project", help="A project id.")]
Version = Annotated[str | None, typer.Option("--expected-version", help="Refuse any other version.")]
Level = Annotated[DataClassification, typer.Option("--max-classification", case_sensitive=False,
                                                   help="The highest data level it may get.")]
Name = Annotated[str, typer.Argument(help="rea or openmaic.")]


def _name(value: str) -> RuntimeName:
    for item in NAMES:
        if item == value:
            return item
    raise ExtensionError("RUNTIME_UNKNOWN")


def runtime_views(found: Runtimes) -> list[dict[str, Any]]:
    views = []
    for name in NAMES:
        item: ReaRuntime | OpenMaicRuntime | None = getattr(found, name)
        state = "NOT_CONFIGURED" if item is None else "ENABLED" if item.enabled else "DISABLED"
        views.append({"name": name, "state": state, "evidence": EVIDENCE,
                      "where": None if item is None else item.endpoint if isinstance(item, OpenMaicRuntime)
                      else " ".join(item.command),
                      "project_ids": list(item.project_ids) if item else [],
                      "max_classification": item.max_classification.value if item else None,
                      "expected_version": item.expected_version if item else None})
    return views


@external_app.command("list")
def external_list(json_output: JsonOption = False) -> None:
    """What is configured. Contacts nothing."""
    with refusals():
        found = runtime_views(ExternalRuntimes(extensions_dir()).settings.load())
    if json_output:
        echo_json({"runtimes": found})
        return
    for item in found:
        typer.echo(f"{item['name']} {item['state']} {item['evidence']} {printable(item['where'] or '')}".rstrip())


@external_app.command("set-rea")
def set_rea(
    command: Annotated[list[str], typer.Argument(help="After --: absolute path of the program, then its arguments, "
                                                 "for example node and REA's own script with the argument mcp.")],
    project: Projects, expected_version: Version = None,
    env: Annotated[list[str] | None, typer.Option("--env", help="NAME of a variable to pass on. Repeat.")] = None,
    max_classification: Level = DataClassification.PUBLIC,
) -> None:
    """Use an installed REA to inspect files you name."""
    with refusals():
        found = known_projects(tuple(project))
        runtime = configured(ReaRuntime, command=tuple(command), env_names=tuple(env or ()),
                             project_ids=tuple(item.project_id for item in found), expected_version=expected_version,
                             max_classification=max_classification, configured_at=datetime.now(UTC))
        typer.echo("PADOS will run: " + printable(" ".join(command)))
        person_confirms("rea", "allow this program")
        if isinstance(runtime, ReaRuntime):
            ExternalRuntimes(extensions_dir()).settings.set_rea(runtime)
    _done("rea", runtime.project_ids)


@external_app.command("set-openmaic")
def set_openmaic(
    endpoint: Annotated[str, typer.Option("--endpoint", help="Address on this computer, e.g. http://127.0.0.1:3000")],
    project: Projects, expected_version: Version = None, max_classification: Level = DataClassification.PUBLIC,
) -> None:
    """Use an OpenMAIC that runs on this computer. It sends learning goals to the model it is configured with."""
    with refusals():
        found = known_projects(tuple(project))
        runtime = configured(OpenMaicRuntime, endpoint=endpoint, expected_version=expected_version,
                             project_ids=tuple(item.project_id for item in found),
                             max_classification=max_classification, configured_at=datetime.now(UTC))
        typer.echo("OpenMAIC chooses its own model, which may be a cloud service. PADOS cannot see or limit that.")
        person_confirms("openmaic", "allow this runtime")
        if isinstance(runtime, OpenMaicRuntime):
            ExternalRuntimes(extensions_dir()).settings.set_openmaic(runtime)
    _done("openmaic", runtime.project_ids)


def _done(name: str, project_ids: tuple[str, ...]) -> None:
    typer.echo(f"configured {name} ({EVIDENCE}). Next: pados external health {name}")
    audited("EXTERNAL_RUNTIME_CONFIGURED", {"runtime": name}, project_ids)


def _switch(name: str, enabled: bool) -> None:
    with refusals():
        settings = ExternalRuntimes(extensions_dir()).settings
        settings.switch(_name(name), enabled)
        projects = getattr(settings.load(), name).project_ids
    typer.echo(f"{'enabled' if enabled else 'disabled'} {name}")
    audited("EXTERNAL_RUNTIME_ENABLED" if enabled else "EXTERNAL_RUNTIME_DISABLED", {"runtime": name}, projects)


@external_app.command("enable")
def external_enable(name: Name) -> None:
    """Use a configured runtime again."""
    with refusals():
        settings = ExternalRuntimes(extensions_dir()).settings.load()
        [view] = [item for item in runtime_views(settings) if item["name"] == _name(name)]
        if view["where"] is None:
            raise ExtensionError("RUNTIME_NOT_CONFIGURED")
        typer.echo(f"{name}: {printable(view['where'])}")
        person_confirms(name, "enable this runtime")
    _switch(name, True)


@external_app.command("disable")
def external_disable(name: Name) -> None:
    """Stop using a runtime and keep its settings."""
    _switch(name, False)


@external_app.command("remove")
def external_remove(name: Name) -> None:
    """Forget the settings. The runtime itself is not touched."""
    with refusals():
        ExternalRuntimes(extensions_dir()).settings.remove(_name(name))
    typer.echo(f"removed {name}")


@external_app.command("health")
def external_health(name: Name) -> None:
    """Start or ask the runtime now and report what it answers."""
    with refusals():
        found = ExternalRuntimes(extensions_dir()).health(_name(name))
    echo_json({**found.model_dump(mode="json"), "evidence": EVIDENCE})
    if found.status.value != "AVAILABLE":
        raise typer.Exit(code=1)


@external_app.command("inspect")
def external_inspect(file: Annotated[Path, typer.Argument(help="The file REA may open.")], project: Project) -> None:
    """Let REA inspect one file. You confirm that you may inspect it."""
    with refusals():
        [found] = known_projects((project,))
        typer.echo(f"REA will open {printable(str(file.absolute()))}. Only for files you own or may inspect.")
        person_confirms("inspect", "allow this once")
        receipt = ExternalRuntimes(extensions_dir()).inspect(found, file)
    echo_json({**receipt.model_dump(mode="json"), "evidence": EVIDENCE})
    if not receipt.accepted_into_loop:
        raise typer.Exit(code=1)


@external_app.command("learn")
def external_learn(goal: Annotated[str, typer.Argument(help="What you want to learn (at most 400 characters).")],
                   project: Project) -> None:
    """Send one learning goal to OpenMAIC. You confirm the text, because its model may be a cloud service."""
    with refusals():
        [found] = known_projects((project,))
        typer.echo(f"OpenMAIC, and the model it chooses, will get: {printable(goal)}")
        person_confirms("learn", "send this once")
        receipt = ExternalRuntimes(extensions_dir()).learn(found, goal)
    echo_json({**receipt.model_dump(mode="json"), "evidence": EVIDENCE})
    if not receipt.accepted_into_loop:
        raise typer.Exit(code=1)


@external_app.command("learn-status")
def external_learn_status(session: Annotated[str, typer.Argument(help="session_ref of 'external learn'.")],
                          project: Project) -> None:
    """Ask OpenMAIC how far a session of this project is."""
    with refusals():
        [found] = known_projects((project,))
        receipt, state = ExternalRuntimes(extensions_dir()).learning_state(found, session)
    echo_json({**receipt.model_dump(mode="json"), "progress": state, "evidence": EVIDENCE})
    if not receipt.accepted_into_loop:
        raise typer.Exit(code=1)
