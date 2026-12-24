# SPDX-License-Identifier: AGPL-3.0-only
"""One registered command in the sandbox of the development factory. There is no way to run it without the sandbox.

The command sees its own copy of the files of the last commit, no network, a fixed environment and no other file of the
person. The sandbox is tested against the real repository before every run.
"""
from __future__ import annotations

import shutil
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePath
from tempfile import TemporaryDirectory
from uuid import uuid4

from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox import Limits, Sandbox, SandboxResult
from pados.dev_factory.sandbox.toolchain import prepare
from pados.dev_factory.shown import without_places
from pados.dev_factory.tree import Repository
from pados.execution.context import redact
from pados.work_kinds.project_checks import PYTHON

OUTPUT_MAX_CHARS = 60_000
NO_SANDBOX, NEEDS_GIT, FILES, PROGRAM, BUSY, CHANGED = (
    "PROJECT_CHECK_NO_SANDBOX", "PROJECT_CHECK_NEEDS_GIT", "PROJECT_CHECK_FILES_NOT_USABLE",
    "PROJECT_CHECK_PROGRAM_NOT_USABLE", "PROJECT_CHECK_BUSY", "PROJECT_CHECK_CHANGED")
_GIT = {"REPOSITORY_IS_NOT_THE_TOP_DIRECTORY", "REPOSITORY_PATH_IS_A_LINK"}
_FILES = {"TREE_PATH_UNSAFE", "TREE_TOO_LARGE", "EXPORT_NOT_WRITTEN", "EXPORT_NOT_THE_CANDIDATE", "EXPORT_NOT_EMPTY"}
_PROGRAM = {"PROGRAM_LIES_IN_THE_PROJECT", "CHECK_COMMAND_NOT_STARTED", "CHECK_PROGRAM_NOT_FOUND"}


class NotRun(Exception):
    """Nothing of the project ran. ``detail`` is the closed code of the part that refused."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class Checked:
    commit: str
    exit_code: int | None
    stopped: str | None
    sources_unchanged: bool
    processes_ended: int
    output: str

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and self.sources_unchanged


def _why(exc: FactoryError) -> NotRun:
    code = exc.code
    if code in _GIT or code.startswith("GIT_"):
        return NotRun(NEEDS_GIT, code)
    if code in _FILES:
        return NotRun(FILES, code)
    if code in _PROGRAM or code.startswith("PLAN_PYTHON"):
        return NotRun(PROGRAM, code)
    return NotRun(NO_SANDBOX, code)


@contextmanager
def _place(area: Path) -> Iterator[Path]:
    """An empty folder of this project's checks. What an interrupted run left there is removed."""
    try:
        with store_lock(area / "run.lock", timeout=2.0):
            work = area / "work"
            shutil.rmtree(work, ignore_errors=True)  # does not follow links or junctions
            work.mkdir(parents=True)
            try:
                yield work
            finally:
                shutil.rmtree(work, ignore_errors=True)
    except StoreLockTimeout:
        raise NotRun(BUSY) from None


def _shown(done: SandboxResult, area: Path) -> str:
    places: dict[PurePath, str] = {area.parent.parent: "<pados>", Path.home(): "<home>"}
    return redact(without_places(done.output.decode("utf-8", "replace"), places))[-OUTPUT_MAX_CHARS:]


@dataclass(frozen=True)
class _Ready:
    repository: Repository
    commit: str
    sandbox: Sandbox
    work: Path


@contextmanager
def _sandboxed(root: Path, python: str, area: Path, approved: object = None) -> Iterator[_Ready]:
    """A sandbox whose boundary was just tested against this project's real repository. Refuses with ``NotRun``."""
    try:
        with _place(area) as work:
            repository = Repository.open(root, "project-check", work)
            commit = repository.commit_of("HEAD", root)
            if approved is not None and approved != commit:  # the files are taken by commit id, so nothing later slips in
                raise NotRun(CHANGED, commit[:12])
            toolchain = prepare(python, area.parent.parent / "factory-toolchains", project=repository.project)
            with Sandbox(f"pados.check.{uuid4().hex[:16]}", toolchain, work / "scratch") as sandbox:
                secrets = [repository.git_dir / "HEAD", repository.git_dir / "config", Path.home() / ".gitconfig"]
                sandbox.verify([item for item in secrets if item.is_file()])
                yield _Ready(repository, commit, sandbox, work)
    except FactoryError as exc:
        raise _why(exc) from None


def last_commit(root: Path) -> str:
    """The commit an approval names. Only Git is asked, without any command the repository's settings name."""
    try:
        with TemporaryDirectory(prefix="pados-commit-") as records:
            return Repository.open(root, "project-check", Path(records)).commit_of("HEAD", root)
    except FactoryError as exc:
        raise _why(exc) from None


def prove(root: Path, python: str, area: Path) -> str:
    """Whether a check of this project could run here: the sandbox is made and tested, and nothing of the project runs.
    The commit that a check would use now."""
    with _sandboxed(root, python, area) as ready:
        ready.repository.entries(ready.repository.tree_of(ready.commit))
        return ready.commit


def run_check(root: Path, check: Mapping[str, object], area: Path) -> Checked:
    """``check``: ``argv``, ``python`` and ``timeout_seconds`` as registered and the approved ``commit``. ``NotRun`` when nothing ran."""
    argv, limit = check["argv"], check["timeout_seconds"]
    if not isinstance(argv, list | tuple) or not isinstance(limit, int):
        raise NotRun(PROGRAM)
    with _sandboxed(root, str(check["python"]), area, str(check.get("commit") or "")) as ready:
        tree, copy = ready.repository.tree_of(ready.commit), ready.work / "exports" / "tree"
        ready.sandbox.prepare_tree(copy)
        ready.repository.export(tree, copy)
        done = ready.sandbox.run([ready.sandbox.toolchain.python if part == PYTHON else str(part) for part in argv], copy,
                                 limits=Limits(), timeout=limit)
        return Checked(ready.commit, done.exit_code, done.stopped, ready.repository.unchanged(tree, copy),
                       done.processes_ended, _shown(done, area))
