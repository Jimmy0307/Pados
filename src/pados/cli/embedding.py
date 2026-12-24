# SPDX-License-Identifier: AGPL-3.0-only
"""``pados model embedding``: the optional download that lets project knowledge find passages by meaning.

``status`` only looks. ``install`` names every file, its size, source and licence, asks a person, and then fetches
exactly those files (or takes them from a folder, without a network). ``remove`` deletes them again. The web page shows
the same state and these commands, and starts the same installation with the control token (``pados.model_downloads``).
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

import typer

from pados.identity.person import NotConfirmed, confirmed
from pados.project_knowledge.tools import ComponentStatus, SemanticComponent, ToolError, load_tools

embedding_app = typer.Typer(no_args_is_help=True, help="Search by meaning: state, installation and removal of its local model.")
MIB = 1024 * 1024
WORD = "install"
HINTS = {
    "ENGINE_PLATFORM_UNSUPPORTED": "The engine is available for 64-bit Windows and glibc Linux with the Python of the PADOS package.",
    "ENGINE_NEEDS_VC_RUNTIME": "A part of the PADOS program is missing. Run the setup program again. With your own Python: install the "
                               "Microsoft Visual C++ Redistributable (x64).",
    "DOWNLOAD_INTERRUPTED": "Run the command again: it goes on where it stopped.",
    "OFFLINE_FILE_MISSING": "`pados model embedding status --json` lists every file name and address.",
    "COMPONENT_IN_USE": "Stop PADOS (pados down) and try again. Nothing was removed.",
    "COMPONENT_DISK_FULL": "Free some disk space and try again.",
    "COMPONENT_BUSY": "Another installation or removal is running.",
}
AFTER = "Restart PADOS (pados down, pados up), then choose Reindex on the Knowledge page for documents that are already imported."


def _refuse(code: str) -> typer.Exit:
    typer.echo(f"REFUSED {code}" + (f"\n{HINTS[code]}" if code in HINTS else ""), err=True)
    return typer.Exit(1)


def _component() -> SemanticComponent:
    try:
        return load_tools().models.component()
    except ToolError as exc:
        raise _refuse(exc.code) from None


def _size(count: int) -> str:
    return f"{count / MIB:.0f} MiB"


def describe(status: ComponentStatus) -> str:
    lines = [f"Search by meaning: {'READY' if status.reason is None else status.reason}", f"Model:  {status.model} ({status.files})",
             f"Engine: {status.engine}", f"Folder: {status.folder}",
             f"Still to download: {_size(status.download_bytes)}; on disk when installed: {_size(status.installed_bytes)}"]
    if status.unfinished_bytes:
        lines.append(f"Already here from an interrupted download: {_size(status.unfinished_bytes)}")
    lines += [f"  {part.kind.lower():6} {part.name} {part.version[:12]} | {_size(part.bytes)} | {part.license} | {part.url}"
              for part in status.parts]
    return "\n".join(lines)


def _progress() -> Callable[[str, int, int], None]:
    shown: dict[str, int] = {}

    def report(name: str, done: int, total: int) -> None:
        tenth = done * 10 // max(total, 1)
        if shown.get(name) != tenth:
            shown[name] = tenth
            typer.echo(f"{name}: {tenth * 10}%", err=True)
    return report


def _consent(status: ComponentStatus, *, offline: bool, accepted: bool) -> None:
    typer.echo(describe(status))
    typer.echo("The files are taken from the folder you named. No network is used." if offline else
               "PADOS downloads exactly these files over HTTPS and checks their SHA-256. Nothing about you or your documents is sent.")
    if not accepted:
        confirmed(f"Type {WORD} to accept the licences above and go on: ", WORD)


@embedding_app.command("status")
def embedding_status(as_json: Annotated[bool, typer.Option("--json", help="Every file with address, size and SHA-256.")] = False) -> None:
    """What is installed, how large it is, where it comes from and under which licence. Changes nothing."""
    status = _component().status()
    document: dict[str, Any] = asdict(status)
    typer.echo(json.dumps(document, indent=2) if as_json else describe(status))


@embedding_app.command("install")
def embedding_install(
    source: Annotated[Path | None, typer.Option("--from", help="A folder with the files, for a computer without a network.")] = None,
    accept: Annotated[bool, typer.Option("--accept-licenses", help="Answers the question in a script: you accept the licences shown.")] = False,
) -> None:
    """Download and verify the engine and the model after you agree."""
    component = _component()
    status = component.status()
    if status.reason is None:
        typer.echo(describe(status))
        return
    folder = source.expanduser() if source is not None else None
    if folder is not None and not folder.is_dir():
        raise _refuse("OFFLINE_FILE_MISSING")
    try:
        _consent(status, offline=folder is not None, accepted=accept)
        component.install(source=folder, progress=_progress())
    except (ToolError, NotConfirmed) as exc:
        raise _refuse(exc.code) from None
    installed = component.status()
    typer.echo(describe(installed))
    if installed.reason is not None:
        raise _refuse(installed.reason)
    typer.echo(AFTER)


@embedding_app.command("remove")
def embedding_remove() -> None:
    """Delete the engine and the model. Your documents and their index stay; search goes on by keyword."""
    try:
        _component().remove()
    except ToolError as exc:
        raise _refuse(exc.code) from None
    typer.echo("Removed. Search works by keyword until the model is installed again.\n"
               "If PADOS is running, stop it and run this command once more: files that it has loaded stay on the disk until then.")
