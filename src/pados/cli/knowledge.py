# SPDX-License-Identifier: AGPL-3.0-only
"""``pados knowledge import-folder``: the files of a folder on this computer as documents of one project.

It shows first what is new, changed, unchanged or refused, asks, and then imports file by file with the same rules as the
web page. Run it again after an interruption or after the files changed: only what is missing is imported. Links are not
followed, hidden files are left out, the folder is not watched, and nothing is deleted.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import unicodedata
from collections.abc import AsyncIterator, Iterator, Sequence
from itertools import batched
from pathlib import Path
from typing import Annotated, Any

import typer

from pados.config import get_settings
from pados.enterprise.classification import DataClassification
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.folders import MAX_FILES, ListedFile
from pados.project_knowledge.service import ImportRequest, KnowledgeService

knowledge_app = typer.Typer(no_args_is_help=True, help="Project knowledge: import a folder of documents.")
ACTOR, BLOCK, TOGETHER = "operator:cli", 1024 * 1024, 8
HINTS = {
    "KNOWLEDGE_FOLDER_TOO_LARGE": f"One import takes at most {MAX_FILES} files and 4 GiB. Choose a folder inside this one.",
    "KNOWLEDGE_PROJECT_NOT_FOUND": "The id of a project is in the address of its page.",
    "KNOWLEDGE_NOT_CONFIGURED": "`pados init` sets up the knowledge database.",
}


@knowledge_app.callback()
def _group() -> None:
    """Keeps the command name although there is only one command."""


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def found_files(root: Path) -> dict[str, Path]:
    """name below the folder -> file. Links, junctions and names that begin with a dot are left out."""
    found: dict[str, Path] = {}
    for folder, folders, names in os.walk(root, followlinks=False):
        here = Path(folder)
        folders[:] = sorted(name for name in folders if not name.startswith(".") and not _is_link(here / name))
        for name in sorted(names):
            path = here / name
            if name.startswith(".") or _is_link(path) or not path.is_file():
                continue
            found[unicodedata.normalize("NFC", path.relative_to(root).as_posix())] = path
            if len(found) > MAX_FILES:
                raise KnowledgeError("KNOWLEDGE_FOLDER_TOO_LARGE")
    return found


def _listed(name: str, path: Path) -> ListedFile:
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        return ListedFile(name, stream.tell(), digest)


async def _blocks(path: Path) -> AsyncIterator[bytes]:
    with path.open("rb") as stream:
        while block := stream.read(BLOCK):
            yield block


def _start(knowledge: KnowledgeService, project: str, folder: str, name: str, path: Path,
           level: DataClassification | None) -> dict[str, Any]:
    request = ImportRequest(name.rsplit("/", 1)[-1], ACTOR, classification=level, folder=folder, path=name)
    try:
        return asyncio.run(knowledge.start_import(project, request, _blocks(path)))
    except KnowledgeError as exc:
        return {"status": "FAILED", "error": exc.code}
    except OSError:
        return {"status": "FAILED", "error": "FILE_NOT_READABLE"}


def imported(knowledge: KnowledgeService, project: str, folder: str, files: Sequence[tuple[str, Path]],
             level: DataClassification | None) -> Iterator[dict[str, Any]]:
    """One result for each file, a few files at a time."""
    for group in batched(files, TOGETHER):
        jobs = [(name, _start(knowledge, project, folder, name, path, level)) for name, path in group]
        knowledge.close()  # waits for these
        for name, job in jobs:
            done = knowledge.job(project, job["id"]) if "id" in job else job
            yield {"path": name, "status": done["status"], "error": done.get("error_code") or done.get("error"),
                   "warnings": done.get("warnings", [])}


def _describe(plan: dict[str, Any]) -> str:
    counts = plan["counts"]
    lines = [f"{state.lower():10} {count}" for state, count in counts.items() if count]
    lines += [f"  refused   {item['path']}: {item['code']}" for item in plan["files"] if item["state"] == "REFUSED"]
    lines += [f"  not in the folder any more (kept in PADOS): {item['path']}" for item in plan["gone"]]
    return "\n".join(lines)


def _say(as_json: bool, line: str) -> None:
    if not as_json:
        typer.echo(line)


def _import(knowledge: KnowledgeService, project: str, root: Path, folder: str, level: DataClassification | None,
            *, yes: bool, as_json: bool) -> dict[str, Any]:
    files = found_files(root)
    if not files:
        raise KnowledgeError("KNOWLEDGE_FOLDER_EMPTY")
    listed = [_listed(name, path) for name, path in files.items()]
    plan = knowledge.library.plan_folder(project, folder, listed)
    _say(as_json, _describe(plan))
    wanted = [item["path"] for item in plan["files"] if item["state"] in {"NEW", "CHANGED"}]
    known = plan["counts"]["KNOWN"]
    if (wanted or known) and not yes and not typer.confirm(f"Import {len(wanted)} files as '{folder}'?", err=as_json):
        return {"plan": plan, "linked": 0, "results": [], "declined": True}
    linked = knowledge.library.link_folder(project, folder, listed) if known else 0
    results = []
    for number, result in enumerate(imported(knowledge, project, folder, [(name, files[name]) for name in wanted], level), 1):
        results.append(result)
        _say(as_json, f"[{number}/{len(wanted)}] {result['status']:9} {result['path']}"
             + (f" {result['error']}" if result["error"] else ""))
    return {"plan": plan, "linked": linked, "results": results, "declined": False}


@knowledge_app.command("import-folder")
def import_folder(
    path: Annotated[Path, typer.Argument(help="The folder on this computer.")],
    project: Annotated[str, typer.Option("--project", help="The project id, as in the address of its page.")],
    name: Annotated[str, typer.Option("--name", help="Under which name PADOS remembers the folder. Default: its own name.")] = "",
    level: Annotated[DataClassification | None, typer.Option("--level", help="Level of new documents. Default: the project's.")] = None,
    yes: Annotated[bool, typer.Option("--yes", help="Import without asking after the preview.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print one JSON object at the end.")] = False,
) -> None:
    """Import new and changed files of a folder; unchanged files are left alone and nothing is deleted."""
    if not path.is_dir():
        typer.echo("REFUSED FOLDER_NOT_FOUND", err=True)
        raise typer.Exit(1)
    root = path.resolve()
    knowledge = KnowledgeService(get_settings())
    try:
        done = _import(knowledge, project, root, name or root.name, level, yes=yes, as_json=as_json)
    except KnowledgeError as exc:
        typer.echo(f"REFUSED {exc.code}" + (f"\n{HINTS[exc.code]}" if exc.code in HINTS else ""), err=True)
        raise typer.Exit(1) from None
    except OSError:
        typer.echo("REFUSED FILE_NOT_READABLE\nClose programs that hold a file of this folder open, then try again.", err=True)
        raise typer.Exit(1) from None
    finally:
        knowledge.close()
        knowledge.dispose()
    failed = sum(1 for item in done["results"] if item["status"] != "SUCCEEDED")
    if as_json:
        typer.echo(json.dumps(done, ensure_ascii=False))
    elif not done["declined"]:
        typer.echo(f"{len(done['results']) - failed} imported, {failed} failed, {done['linked']} linked to known documents.")
    if failed:
        raise typer.Exit(1)
