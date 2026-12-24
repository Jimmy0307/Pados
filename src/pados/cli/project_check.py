# SPDX-License-Identifier: AGPL-3.0-only
"""``pados project check``: the commands a work request may name for a project, such as its own tests.

Registering needs a person at the terminal, because the command runs the project's code. It is refused where the sandbox
of the development factory cannot be made and tested; there is no way to run it without the sandbox.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import typer
from sqlalchemy import text

from pados.config import get_settings
from pados.db import session_scope
from pados.dev_factory.project_checks.sandboxed import NotRun, prove
from pados.dev_factory.sandbox.workplace import LEFTOVER_HELP
from pados.identity.person import NotConfirmed, confirmed
from pados.work_kinds.project_checks import CheckError, ProjectCheck, check_of, registered_checks

check_app = typer.Typer(no_args_is_help=True, help="Commands of a project that a work request may name. They run only in the sandbox.")
Project = Annotated[UUID, typer.Argument(help="The project id.")]
_ERRORS = (CheckError, NotRun, NotConfirmed, OSError)
_HELP = {
    "PROJECT_CHECK_NO_SANDBOX": "This computer cannot provide the sandbox, so the command is not registered. PADOS never runs a "
                                "project's code without it.",
    "PROJECT_CHECK_NEEDS_GIT": "The project folder must be the top folder of a Git repository with at least one commit.",
    "PROJECT_CHECK_FILES_NOT_USABLE": "The files of the last commit cannot be copied on this system.",
    "PROJECT_CHECK_PROGRAM_NOT_USABLE": "The Python named with --python cannot be used in the sandbox.",
    "PROJECT_CHECK_BUSY": "Another check of this project is running. Try again when it is over.",
    "PROJECT_CHECK_LEFTOVER_STAYS": "Many folders of earlier checks cannot be removed. The first is named above. " + LEFTOVER_HELP,
    "PROJECT_CHECK_PYTHON_NOT_ABSOLUTE": "Give the full path of the project's Python with --python.",
    "A_PERSON_AT_A_TERMINAL_IS_REQUIRED": "Run this command yourself in a terminal window.",
}


def _show(document: Any) -> None:
    typer.echo(json.dumps(document, indent=2, ensure_ascii=False))


def _refuse(exc: Exception) -> typer.Exit:
    code = getattr(exc, "code", "PROJECT_CHECK_FAILED")
    detail = getattr(exc, "detail", "")
    typer.echo(f"REFUSED {code}" + (f" ({detail})" if detail else ""), err=True)
    if code in _HELP:
        typer.echo(_HELP[code], err=True)
    return typer.Exit(1)


def _project_root(project_id: UUID) -> Path:
    with session_scope() as session:
        found = session.execute(text("SELECT root_path FROM projects WHERE id = CAST(:id AS uuid)"),
                                {"id": str(project_id)}).scalar_one_or_none()
    if found is None:
        raise CheckError("PROJECT_NOT_FOUND")
    return Path(str(found))


def _view(check: ProjectCheck) -> dict[str, Any]:
    return {"name": check.name, "command": list(check.argv), "python": check.python, "timeout_seconds": check.timeout_seconds}


@check_app.command("add", context_settings={"ignore_unknown_options": True})
def check_add(
    project_id: Project,
    command: Annotated[list[str], typer.Argument(help="The exact arguments after --, for example: -- {python} -m pytest -q")],
    name: Annotated[str, typer.Option("--name", help="A short name, for example tests.")],
    python: Annotated[Path, typer.Option("--python", help="Full path of the project's Python. Its packages are copied for the sandbox.")],
    timeout: Annotated[int, typer.Option("--timeout", min=1, max=420, help="Seconds.")] = 300,
) -> None:
    """Register a command, or replace the one with this name. The sandbox is tested first; the command does not run now."""
    checks = registered_checks(get_settings())
    try:
        check = check_of(name=name, argv=tuple(command), python=str(python), timeout_seconds=timeout)
        commit = prove(_project_root(project_id), check.python, checks.area / project_id.hex)
        _show({**_view(check), "sandbox": "tested", "last_commit": commit})
        confirmed(f"Type {name} to let work requests of this project run this command in the sandbox: ", name)
        checks.store.put(str(project_id), check)
        _show({"registered": name, "next": "Choose the kind of work 'Run this project's own checks' in the Control Center."})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@check_app.command("list")
def check_list(project_id: Project) -> None:
    """The commands registered for a project."""
    try:
        _show({"checks": [_view(item) for item in registered_checks(get_settings()).store.of_project(str(project_id))]})
    except _ERRORS as exc:
        raise _refuse(exc) from None


@check_app.command("remove")
def check_remove(project_id: Project, name: Annotated[str, typer.Argument(help="The name of the check.")]) -> None:
    """Take a command away. A request that already names it is refused when it would run."""
    try:
        registered_checks(get_settings()).store.remove(str(project_id), name)
        _show({"removed": name})
    except _ERRORS as exc:
        raise _refuse(exc) from None
