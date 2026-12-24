# SPDX-License-Identifier: AGPL-3.0-only
"""What the commands ``pados mcp``, ``pados skill`` and ``pados external`` share."""
from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer

from pados.config import get_settings
from pados.control.service import append_sync_event
from pados.db.engine import session_scope
from pados.extensions.store import RUNS_AS_ADMINISTRATOR, ExtensionError
from pados.extensions.text import visible
from pados.identity.person import NotConfirmed, confirmed

JsonOption = Annotated[bool, typer.Option("--json", help="Print one JSON document.")]


_ADVICE = {RUNS_AS_ADMINISTRATOR: "PADOS runs as administrator. End it and start it normally.\nPADOS 正以系統管理員身分執行。請結束它，再以一般方式啟動。"}


def fail(code: str) -> NoReturn:
    typer.echo(code, err=True)
    if code in _ADVICE:
        typer.echo(_ADVICE[code], err=True)
    raise typer.Exit(code=1)


@contextmanager
def refusals() -> Iterator[None]:
    """A refusal ends the command with its closed code on standard error."""
    try:
        yield
    except ExtensionError as exc:
        fail(exc.code)


def echo_json(payload: dict[str, Any]) -> None:
    typer.echo(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True, default=str))


def printable(value: str) -> str:
    """One line for a terminal: control and direction characters of a stranger's text become escapes."""
    return "".join(ch if visible(ch) else ch.encode("unicode_escape").decode("ascii") for ch in value)


def printable_text(value: str) -> str:
    """The same for a longer text; its line breaks stay."""
    return "\n".join(printable(line) for line in value.replace("\r\n", "\n").split("\n"))


def extensions_dir() -> Path:
    return Path(get_settings().extensions_dir).resolve()


def record_owner_event(event: str, payload: dict[str, Any], project_ids: tuple[str, ...]) -> bool:
    """An audit entry of a change the owner made. False when the database could not take it; the change stays."""
    try:
        with session_scope(get_settings()) as session:
            for project_id in project_ids:
                append_sync_event(session, project_id, event, payload)
        return True
    except Exception:  # noqa: BLE001 - reported by the caller; a revocation must not depend on the database
        return False


def audited(event: str, payload: dict[str, Any], project_ids: tuple[str, ...]) -> None:
    if not record_owner_event(event, payload, project_ids):
        typer.echo("EXTENSION_AUDIT_UNAVAILABLE", err=True)


def person_confirms(word: str, what: str) -> None:
    """Only a person at a real terminal gives access or approves: neither a script nor an agent with piped input."""
    try:
        confirmed(f"Type {word} to {what}: ", word)
    except NotConfirmed as exc:
        raise ExtensionError(exc.code) from None
