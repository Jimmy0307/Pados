# SPDX-License-Identifier: AGPL-3.0-only
"""``pados goal``, ``pados schedule`` and ``pados research``: the same routes as the Control Center, for the terminal.

They read, write a draft, and pause or resume. Confirming a goal, approving a step and accepting a result stay in the
Control Center, where the person sees the complete content.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid4

import typer

from pados.extensions.terminal import printable
from pados.identity.cli import BaseUrlOption, JsonOption, TokenFileOption, call_api, show_json

goal_app = typer.Typer(no_args_is_help=True, help="Goals of a project: list, show, write a draft.")
schedule_app = typer.Typer(no_args_is_help=True, help="Schedules: list, show, pause, resume. Each time still needs your approval.")
research_app = typer.Typer(no_args_is_help=True, help="Research campaigns: list and show.")
Project = Annotated[UUID, typer.Option("--project", help="The project id (pados project list).")]
Goal = Annotated[UUID, typer.Argument(help="The goal id.")]
Schedule = Annotated[UUID, typer.Argument(help="The schedule id.")]


def _lines(rows: list[dict[str, Any]], line: Callable[[dict[str, Any]], str], none: str) -> None:
    for row in rows:
        typer.echo(printable(line(row)))
    if not rows:
        typer.echo(none)


@goal_app.command("list")
def goal_list(project: Project, json_output: JsonOption = False, base_url: BaseUrlOption = None,
              token_file: TokenFileOption = None) -> None:
    """The goals of a project, the newest first."""
    found = call_api("GET", f"/control/projects/{project}/goals", base_url=base_url, token_file=token_file)
    if json_output:
        return show_json(found)
    _lines(found["goals"], lambda row: f"{row['id']} {row['status']} v{row['version']} {row['objective']}",
           "No goals. To write one: pados goal add --project ID --objective TEXT --outcome TEXT --criterion TEXT")


@goal_app.command("show")
def goal_show(goal: Goal, project: Project, json_output: JsonOption = False, base_url: BaseUrlOption = None,
              token_file: TokenFileOption = None) -> None:
    """One goal with its tasks and plans."""
    found = call_api("GET", f"/control/projects/{project}/goals/{goal}", base_url=base_url, token_file=token_file)
    if json_output:
        return show_json(found)
    row = found["goal"]
    typer.echo(printable(f"{row['objective']}\n{row['status']} v{row['version']}"))
    for label, name in (("Outcome", "desired_outcomes"), ("Done when", "success_criteria"), ("Limit", "constraints")):
        for item in row[name]:
            typer.echo(printable(f"{label}: {item}"))
    _lines(found["tasks"], lambda task: f"Task {task['id']} {task['title']}", "No tasks.")
    _lines(found["plans"], lambda plan: f"Plan {plan['id']} {plan['status']}", "No plans.")


@goal_app.command("add")
def goal_add(
    project: Project,
    objective: Annotated[str, typer.Option("--objective", help="What you want to reach.")],
    outcome: Annotated[list[str], typer.Option("--outcome", help="A result you want. Repeat.")],
    criterion: Annotated[list[str], typer.Option("--criterion", help="How you will see that it is reached. Repeat.")],
    limit: Annotated[list[str] | None, typer.Option("--limit", help="Something that must hold. Repeat.")] = None,
    base_url: BaseUrlOption = None, token_file: TokenFileOption = None,
) -> None:
    """Write a goal as a draft. You confirm it in the Control Center."""
    found = call_api("POST", f"/control/projects/{project}/goals", base_url=base_url, token_file=token_file, body={
        "objective": objective, "desired_outcomes": outcome, "success_criteria": criterion, "constraints": limit or [],
        "idempotency_key": f"cli:{uuid4()}"})["goal"]
    typer.echo(f"{found['id']} {found['status']}")
    typer.echo("Next: read and confirm it in the Control Center, page Work.")


@schedule_app.command("list")
def schedule_list(project: Annotated[UUID | None, typer.Option("--project", help="Only this project.")] = None,
                  json_output: JsonOption = False, base_url: BaseUrlOption = None, token_file: TokenFileOption = None) -> None:
    """All schedules, the next one first, and whether the part that asks at the set time is running."""
    path = f"/control/projects/{project}/schedules" if project else "/control/schedules"
    found = call_api("GET", path, base_url=base_url, token_file=token_file)
    if json_output:
        return show_json(found)
    typer.echo(f"Runner: {found['runner']['state']}")
    _lines(found["schedules"], lambda row: f"{row['id']} {row['status']} next={row['next_run_at'] or '-'} {row['work_kind']} "
                                           f"{row['title']}", "No schedules. You set one up in the Control Center.")


def _schedule(schedule: UUID, base_url: str | None, token_file: Path | None) -> dict[str, Any]:
    found = call_api("GET", f"/control/schedules/{schedule}", base_url=base_url, token_file=token_file)
    return dict(found["schedule"])


@schedule_app.command("show")
def schedule_show(schedule: Schedule, base_url: BaseUrlOption = None, token_file: TokenFileOption = None) -> None:
    """One schedule with its next times and what became of the last ones, as JSON."""
    show_json(_schedule(schedule, base_url, token_file))


def _change(schedule: UUID, action: str, base_url: str | None, token_file: Path | None) -> None:
    revision = _schedule(schedule, base_url, token_file)["revision"]
    found = call_api("POST", f"/control/schedules/{schedule}/{action}", base_url=base_url, token_file=token_file,
                     body={"expected_revision": revision})["schedule"]
    typer.echo(f"{found['id']} {found['status']} next={found['next_run_at'] or '-'}")


@schedule_app.command("pause")
def schedule_pause(schedule: Schedule, base_url: BaseUrlOption = None, token_file: TokenFileOption = None) -> None:
    """It asks for nothing more until you resume it."""
    _change(schedule, "pause", base_url, token_file)


@schedule_app.command("resume")
def schedule_resume(schedule: Schedule, base_url: BaseUrlOption = None, token_file: TokenFileOption = None) -> None:
    """It asks again from its next time. Each request still waits for your approval."""
    _change(schedule, "resume", base_url, token_file)


@research_app.command("list")
def research_list(project: Project, json_output: JsonOption = False, base_url: BaseUrlOption = None,
                  token_file: TokenFileOption = None) -> None:
    """The research campaigns of a project."""
    found = call_api("GET", f"/control/projects/{project}/research", base_url=base_url, token_file=token_file)
    if json_output:
        return show_json(found)
    _lines(found["campaigns"], lambda row: f"{row['goal_id']} {row['status']} steps={row['used']}/{row['budget']} "
                                           f"evidence={row['evidence']} {row['question']}",
           "No research campaigns. You start one in the Control Center.")


@research_app.command("show")
def research_show(goal: Goal, project: Project, base_url: BaseUrlOption = None, token_file: TokenFileOption = None) -> None:
    """One campaign: its question, hypotheses, evidence, steps and what can be asked next, as JSON."""
    show_json(call_api("GET", f"/control/projects/{project}/research/{goal}", base_url=base_url, token_file=token_file)["campaign"])
