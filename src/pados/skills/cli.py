# SPDX-License-Identifier: AGPL-3.0-only
"""``pados skill add|list|show|enable|disable|remove``."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from pados.extensions.terminal import (
    JsonOption,
    audited,
    echo_json,
    extensions_dir,
    person_confirms,
    printable,
    printable_text,
    refusals,
)
from pados.mcp_server.cli import known_projects
from pados.skills.store import SkillEntry, SkillStore

skill_app = typer.Typer(no_args_is_help=True, help="Reviewed instructions a plan may choose. They grant no permission.")
Name = Annotated[str, typer.Argument(help="The skill's name.")]
Project = Annotated[str, typer.Option("--project", help="A project id.")]


def skill_view(entry: SkillEntry) -> dict[str, Any]:
    return {**entry.facts.model_dump(mode="json"), "sha256": entry.sha256,
            "projects": [{"project_id": item.project_id, "state": entry.state(item.project_id)} for item in entry.enabled]}


@skill_app.command("add")
def skill_add(file: Annotated[Path, typer.Argument(help="A Markdown file with the skill's header.")]) -> None:
    """Copy a skill into PADOS, or a new version of it. Enables nothing."""
    with refusals():
        entry = SkillStore(extensions_dir()).add(file)
    typer.echo(f"added {entry.facts.name} {entry.facts.version} {entry.sha256}")
    typer.echo(f"Next: pados skill enable {entry.facts.name} --project PROJECT_ID")


@skill_app.command("list")
def skill_list(json_output: JsonOption = False) -> None:
    """The skills, and for which projects a person enabled them."""
    with refusals():
        store = SkillStore(extensions_dir())
        found = [{**skill_view(item), "original_file_changed": store.original_changed(item)} for item in store.list()]
    if json_output:
        echo_json({"skills": found})
        return
    if not found:
        typer.echo("No skills.")
    for item in found:
        states = " ".join(f"{one['project_id']}={one['state']}" for one in item["projects"]) or "enabled nowhere"
        note = " (the original file has another text now; add it again to use that)" if item["original_file_changed"] else ""
        typer.echo(f"{item['name']} {item['version']} {item['sha256'][:12]} {states}{note}")


def _show(entry: SkillEntry, text: str) -> None:
    typer.echo(f"Skill {entry.facts.name} {entry.facts.version} from {printable(entry.origin)}")
    typer.echo("--- the complete text a model would get ---")
    typer.echo(printable_text(text))
    typer.echo(f"--- digest {entry.sha256} ---")


@skill_app.command("show")
def skill_show(name: Name) -> None:
    """The complete text."""
    with refusals():
        store = SkillStore(extensions_dir())
        entry = store.get(name)
        _show(entry, store.text(entry))


@skill_app.command("enable")
def skill_enable(name: Name, project: Project) -> None:
    """Show the text and allow plans of one project to choose exactly this text."""
    with refusals():
        store = SkillStore(extensions_dir())
        [found] = known_projects((project,))
        entry = store.get(name)
        _show(entry, store.text(entry))
        person_confirms(entry.sha256[:8], "enable this text")
        store.enable(name, entry.sha256, found.project_id)
    typer.echo(f"enabled {name}. In a factory plan: "
               f'"skills": [{{"name": "{name}", "sha256": "{entry.sha256}", "project_id": "{found.project_id}"}}]')
    audited("SKILL_ENABLED", {"skill": name, "sha256": entry.sha256}, (found.project_id,))


@skill_app.command("disable")
def skill_disable(name: Name, project: Project) -> None:
    """End the use in one project. A run that chose the skill stops at its next step."""
    with refusals():
        store = SkillStore(extensions_dir())
        store.disable(name, project)
    typer.echo(f"disabled {name}")
    audited("SKILL_DISABLED", {"skill": name}, (project,))


@skill_app.command("remove")
def skill_remove(name: Name) -> None:
    """Forget a skill in every project. The original file is not touched."""
    with refusals():
        store = SkillStore(extensions_dir())
        entry = store.get(name)
        store.remove(name)
    typer.echo(f"removed {name}")
    audited("SKILL_REMOVED", {"skill": name}, tuple(item.project_id for item in entry.enabled))
