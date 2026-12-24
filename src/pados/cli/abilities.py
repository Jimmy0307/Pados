# SPDX-License-Identifier: AGPL-3.0-only
"""``pados abilities``: what PADOS can do on this computer now, read from the registries that decide it.

Kinds of work and models come from the running server, because it decides what is ready. Without a server the kinds are
those that are installed, and the models are not listed: their state is not known then.
"""
from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

import typer

from pados.extensions.terminal import echo_json, extensions_dir, printable, refusals
from pados.identity.cli import ApiRefused, BaseUrlOption, JsonOption, TokenFileOption, request_api
from pados.mcp_gateway.registry import ServerStore
from pados.project_knowledge.indexing import installed_embedding
from pados.skills.store import SkillStore
from pados.work_kinds import registry


def _skills(project: str | None) -> list[dict[str, Any]]:
    return [{"name": item.facts.name, "version": item.facts.version,
             "projects": {one.project_id: item.state(one.project_id) for one in item.enabled if project in {None, one.project_id}}}
            for item in SkillStore(extensions_dir()).list()]


def _mcp_tools(project: str | None) -> list[dict[str, Any]]:
    return [{"server": server.server_id, "server_enabled": server.enabled, "tool": tool.name, "state": tool.state}
            for server in ServerStore(extensions_dir()).list() if project is None or project in server.project_ids
            for tool in server.tools]


def _from_server(project: str | None, base_url: str | None, token_file: Any) -> dict[str, Any]:
    query = f"?project_id={project}" if project else ""
    try:
        kinds = request_api("GET", f"/control/work-kinds{query}", base_url=base_url, token_file=token_file)
        models = request_api("GET", "/control/models", base_url=base_url, token_file=token_file)
    except ApiRefused as exc:
        found = registry.discover()
        return {"server": exc.code, "models": None, "problems": list(found.problems),
                "kinds": [{**registry.kind_view(kind), "refusal": None} for kind in found.kinds.values()]}
    return {"server": "ANSWERED", "models": models["models"], "kinds": kinds["kinds"], "problems": kinds["problems"]}


def _print(found: dict[str, Any], project: str | None) -> None:
    typer.echo("Kinds of work" + ("" if project else " (add --project ID to see what is ready for a project)"))
    for kind in found["kinds"]:
        typer.echo(printable(f"  {kind['id']}: {kind['label']['en']}" + (f" - not now: {kind['refusal']}" if kind["refusal"] else "")))
    typer.echo("Skills" if found["skills"] else "Skills: none. To add one: pados skill add FILE")
    for skill in found["skills"]:
        states = " ".join(f"{key}={value}" for key, value in skill["projects"].items()) or "enabled nowhere"
        typer.echo(printable(f"  {skill['name']} {skill['version']} {states}"))
    typer.echo("MCP tools" if found["mcp_tools"] else "MCP tools: none. To register a server: pados mcp server add")
    for tool in found["mcp_tools"]:
        off = "" if tool["server_enabled"] else " (server disabled)"
        typer.echo(printable(f"  {tool['server']}/{tool['tool']} {tool['state']}{off}"))
    _print_models(found)


def _print_models(found: dict[str, Any]) -> None:
    if found["models"] is None:
        typer.echo(f"Models: not known, the PADOS server did not answer ({found['server']})")
    else:
        typer.echo("Models" if found["models"] else "Models: none found. To see what fits: pados model")
        for model in found["models"]:
            typer.echo(printable(f"  {model['model']} at {model['provider_name']}: {model['governance']}"))
    embedding = found["embedding"]
    typer.echo(f"Search by meaning: {embedding['model']} " + ("installed" if embedding["installed"] else
               "not installed. To install it: pados model embedding install"))
    for problem in found["problems"]:
        typer.echo(printable(f"Problem: {problem}"), err=True)


def abilities(
    project: Annotated[UUID | None, typer.Option("--project", help="Show what is ready for this project.")] = None,
    json_output: JsonOption = False, base_url: BaseUrlOption = None, token_file: TokenFileOption = None,
) -> None:
    """What PADOS can do now: kinds of work, skills, MCP tools and models."""
    chosen = str(project) if project else None
    with refusals():
        found = {**_from_server(chosen, base_url, token_file), "skills": _skills(chosen), "mcp_tools": _mcp_tools(chosen),
                 "embedding": installed_embedding()}
    echo_json(found) if json_output else _print(found, chosen)
