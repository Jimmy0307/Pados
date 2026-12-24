# SPDX-License-Identifier: AGPL-3.0-only
"""One question to one language server, inside the sandbox of the development factory. There is no way around the sandbox.

The server sees a copy of the source files, which it can not change, its own program and a Python, both read-only, and nothing
else: no network, no other file of the person, no environment. The boundary is tested before every run.
"""
from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from pados.connectivity.storage import StoreLockTimeout
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox import Limits, Sandbox, SandboxResult
from pados.dev_factory.sandbox.toolchain import prepare
from pados.dev_factory.sandbox.workplace import LeftoverStays, working_folder
from pados.dev_factory.tree import project_folders
from pados.packs.language_servers import inside, protocol
from pados.packs.language_servers.answer import TOO_MANY, Answer, AnswerInvalid, Reader, read_answer
from pados.packs.language_servers.copy_check import untouched
from pados.packs.language_servers.install import digest_of
from pados.packs.language_servers.project import Project
from pados.packs.language_servers.servers import SERVERS, KnownServer
from pados.work_kinds.contract import ToolRefused
from pados.work_kinds.language_servers import ServerNotUsable

SECONDS = 300  # for the conversation; the kind of work itself may take 600
LIMITS = Limits()  # on Linux every thread counts as a program, and a server starts more of them on a computer with more processors
BUSY_SECONDS = 30.0


@dataclass(frozen=True)
class Allowed:
    """A server the owner allowed, as the step gets it."""

    server: KnownServer
    version: str
    sha256: str
    folder: Path
    area: Path


@dataclass(frozen=True)
class Asked:
    answer: Answer
    reader: Reader
    hidden: Mapping[Path, str]  # folders of this computer, and the word that stands for each


def allowed_of(given: object) -> Allowed:
    known = SERVERS.get(str(given.get("name"))) if isinstance(given, dict) else None
    if known is None or not isinstance(given, dict):
        raise ToolRefused("LANGUAGE_SERVER_NOT_ALLOWED")
    return Allowed(known, str(given["version"]), str(given["sha256"]), Path(str(given["folder"])), Path(str(given["area"])))


@contextmanager
def _place(area: Path) -> Iterator[Path]:
    """Two servers at a time would need too much memory, so there is one working folder at a time."""
    try:
        with working_folder(area, timeout=BUSY_SECONDS) as work:
            yield work
    except StoreLockTimeout:
        raise ToolRefused("LANGUAGE_SERVER_BUSY") from None
    except LeftoverStays as exc:
        raise ToolRefused("LANGUAGE_SERVER_LEFTOVER_STAYS", str(exc.path)) from None


def _private(root: Path) -> list[Path]:
    """Files the sandbox must not be able to read, tried before every run."""
    wanted = (root / ".git" / "HEAD", root / ".git" / "config", Path.home() / ".gitconfig",
              *sorted(item for item in root.iterdir() if item.is_file())[:3])
    return [item for item in wanted if item.is_file()]


def _files(project: Project, own: Mapping[str, bytes]) -> dict[str, bytes]:
    """Everything that belongs in the copy: the settings of PADOS and the source files."""
    return {**own, **{item.path: item.data for item in project.files.values()}}


def _write(sandbox: Sandbox, tree: Path, files: Mapping[str, bytes], job: Mapping[str, Any]) -> None:
    client, copy = tree / "client", tree / "project"
    for folder in (client, copy):
        folder.mkdir()
        sandbox.close_folder(folder)
    for module in (inside, protocol):
        source = Path(str(module.__file__))
        shutil.copyfile(source, client / source.name)
    (client / "job.json").write_text(json.dumps(job), encoding="ascii")
    for path, data in files.items():
        place = copy / PurePosixPath(path)
        try:
            place.parent.mkdir(parents=True, exist_ok=True)
            with place.open("xb") as stream:
                stream.write(data)
        except OSError:  # a path too long for this system, or two names that are one here
            raise ToolRefused("CODE_FILE_NOT_COPIED", path) from None


def _answer(done: SandboxResult, tree: Path, files: Mapping[str, bytes]) -> Answer:
    if done.exit_code != 0:
        raise ToolRefused("LANGUAGE_SERVER_GAVE_NO_ANSWER", done.stopped or "")
    if not untouched(tree / "project", files):
        raise ToolRefused("LANGUAGE_SERVER_CHANGED_THE_COPY")
    try:
        return read_answer(tree / "answer.json")
    except AnswerInvalid:
        raise ToolRefused("LANGUAGE_SERVER_GAVE_NO_ANSWER", "ANSWER_INVALID") from None


def no_answer(answer: Answer) -> ToolRefused:
    """Why a conversation that came to nothing did."""
    if answer.detail == TOO_MANY:
        return ToolRefused("LANGUAGE_SERVER_TOO_MANY_PROGRAMS", str(LIMITS.processes))
    return ToolRefused("LANGUAGE_SERVER_GAVE_NO_ANSWER", answer.state)


def _checked(allowed: Allowed) -> None:
    try:
        same = allowed.folder.is_dir() and digest_of(allowed.folder) == allowed.sha256
    except (OSError, ServerNotUsable):
        same = False
    if not same:
        raise ToolRefused("LANGUAGE_SERVER_COPY_CHANGED", allowed.server.label)


def ask(root: Path, allowed: Allowed, project: Project, question: Mapping[str, Any], *, seconds: int | None = None) -> Asked:
    """``question``: ``places`` or ``problems`` as ``inside.py`` reads them. Refuses with ``ToolRefused`` when nothing was answered."""
    known, area, seconds = allowed.server, allowed.area, SECONDS if seconds is None else seconds
    _checked(allowed)
    try:
        with _place(area) as work:
            folders = project_folders(root)
            python = str(getattr(sys, "_base_executable", sys.executable))
            toolchain = prepare(python, area.parent / "factory-toolchains", project=folders)
            toolchain = replace(toolchain, roots=(*toolchain.roots, allowed.folder))
            with Sandbox(f"pados.check.{uuid4().hex[:16]}", toolchain, work / "scratch") as sandbox:
                sandbox.verify(_private(root))
                tree = work / "exports" / "tree"
                sandbox.prepare_tree(tree)
                files = _files(project, known.own_files)
                _write(sandbox, tree, files, {
                    "server": known.command(allowed.folder), "settings": dict(known.settings), "options": {}, "seconds": seconds,
                    "languages": dict(known.languages), **question})
                done = sandbox.run([toolchain.python, "-I", "client/inside.py"], tree, limits=LIMITS, timeout=seconds + 20)
                answer = _answer(done, tree, files)
                copy = str(tree / "project") if sys.platform == "win32" else "/work/project"
                hidden = {tree / "project": "<project>", Path(copy): "<project>", tree: "<sandbox>", allowed.folder: "<server>",
                          area.parent: "<pados>", Path.home(): "<home>"}
                return Asked(answer, Reader(project, answer.encoding, copy, str(allowed.folder)), hidden)
    except FactoryError as exc:
        raise ToolRefused("LANGUAGE_SERVER_NO_SANDBOX", exc.code) from None
