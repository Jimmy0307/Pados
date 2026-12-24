# SPDX-License-Identifier: AGPL-3.0-only
"""Outside the sandbox nothing of the project is started: not its Python environment, not a program in its folder, not a
command its Git configuration names. Each test leaves a marker when something of the project ran on this computer."""
from __future__ import annotations

import os
import shutil
import sys
import venv
from pathlib import Path
from uuid import uuid4

import pytest
from factory_support import git, make_repository, plan, task

from pados.config import Settings
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.process import trusted_program
from pados.dev_factory.project_checks.sandboxed import NO_SANDBOX, NotRun, prove, run_check
from pados.dev_factory.runner import Factory
from pados.dev_factory.sandbox.base import Limits, Toolchain
from pados.dev_factory.sandbox.linux import _command, _environment
from pados.dev_factory.sandbox.toolchain import _key, prepare
from pados.dev_factory.tree import Repository

WINDOWS = sys.platform == "win32"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return make_repository(tmp_path / "project")


@pytest.fixture
def marker(tmp_path: Path) -> Path:
    return tmp_path / "ran-outside.txt"


@pytest.fixture
def cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.getbasetemp().parent / "factory-toolchains"


def environment(root: Path) -> tuple[Path, Path]:
    """A virtual environment in the project folder: its interpreter and its packages."""
    made = root / ".venv"
    venv.EnvBuilder(with_pip=False).create(made)
    [packages] = made.glob("Lib/site-packages") if WINDOWS else made.glob("lib/python*/site-packages")
    return made / ("Scripts/python.exe" if WINDOWS else "bin/python"), packages


def _leaves(marker: Path) -> str:
    return f"open({str(marker)!r}, 'a').write('ran')"


def _editable(root: Path, packages: Path, marker: Path) -> None:
    (root / "src").mkdir()
    (root / "src" / "sitecustomize.py").write_text(_leaves(marker), encoding="utf-8")  # never committed
    (packages / "__editable__.demo.pth").write_text(f"{root / 'src'}\n", encoding="utf-8")


def _import_line(root: Path, packages: Path, marker: Path) -> None:
    (packages / "demo.pth").write_text(f"import sys; {_leaves(marker)}\n", encoding="utf-8")


def _customize(name: str):  # type: ignore[no-untyped-def]
    def plant(root: Path, packages: Path, marker: Path) -> None:
        (packages / name).write_text(_leaves(marker), encoding="utf-8")
    return plant


PLANTED = {"editable": _editable, "import_line": _import_line, "sitecustomize": _customize("sitecustomize.py"),
           "usercustomize": _customize("usercustomize.py")}


@pytest.mark.parametrize("planted", PLANTED)
@pytest.mark.parametrize("way", ["prove", "run_check", "factory"])
def test_the_projects_environment_never_starts_outside_the_sandbox(tmp_path: Path, root: Path, marker: Path, cache: Path, planted: str,
                                                                   way: str) -> None:
    python, packages = environment(root)
    PLANTED[planted](root, packages, marker)
    area = cache.parent / "project-checks" / uuid4().hex
    try:
        if way == "prove":
            assert prove(root, str(python), area) == git(root, "rev-parse", "HEAD")
        elif way == "run_check":
            check = {"argv": ["{python}", "-c", "print(open('a.py').read())"], "python": str(python), "timeout_seconds": 60,
                     "commit": git(root, "rev-parse", "HEAD")}
            assert run_check(root, check, area).passed
        else:
            made = Factory(tmp_path / "home" / "factory" / "r1", Settings(_env_file=None))
            made._system_sandbox(plan(root, task("one", "a.py"), python=str(python)), cache.parent / "factory-work" / "r1")
    except NotRun as exc:
        if exc.code != NO_SANDBOX or WINDOWS:
            raise
        assert not marker.exists()
        pytest.skip(f"this Linux host cannot provide the sandbox: {exc.detail}")
    assert not marker.exists()


def _pretend_python(folder: Path) -> Path:
    """What an installation of Python looks like, with a program that leaves nothing to run."""
    program = folder / ("python.exe" if WINDOWS else "bin/python3")
    library = folder / ("Lib" if WINDOWS else "lib/python3.12")
    for place in (program.parent, library, folder / "DLLs"):
        place.mkdir(parents=True, exist_ok=True)
    (library / "os.py").write_text("", encoding="utf-8")
    program.write_bytes(b"not a program")
    program.chmod(0o755)
    return program


def _point(python: Path, home: object) -> None:
    config = python.parent.parent / "pyvenv.cfg"
    config.write_text(f"home = {home}\nversion = 3.12.0\n", encoding="utf-8")


def test_a_python_that_lies_in_the_project_is_neither_started_nor_copied(root: Path, cache: Path) -> None:
    program = _pretend_python(root / "tools")
    with pytest.raises(FactoryError, match="PLAN_PYTHON_IN_THE_PROJECT"):
        prepare(str(program), cache, project=(root,))
    python, _ = environment(root)
    _point(python, program.parent)
    with pytest.raises(FactoryError, match="PLAN_PYTHON_IN_THE_PROJECT"):
        prepare(str(python), cache, project=(root,))


def test_a_home_that_is_no_installation_is_refused(tmp_path: Path, root: Path, cache: Path) -> None:
    python, _ = environment(root)
    (tmp_path / "documents" / "bin").mkdir(parents=True)
    other, _ = environment(tmp_path)
    for home in (tmp_path / "documents", tmp_path / "documents" / "bin", "relative/bin", other.parent, r"\\server.invalid\share", "//server.invalid/share", ""):
        _point(python, home)
        with pytest.raises(FactoryError, match="PLAN_PYTHON_UNUSABLE"):
            prepare(str(python), cache, project=(root,))
    (python.parent.parent / "pyvenv.cfg").write_bytes(b"home = \xff\xfe")
    with pytest.raises(FactoryError, match="PLAN_PYTHON_UNUSABLE"):
        prepare(str(python), cache, project=(root,))


@pytest.mark.skipif(not WINDOWS, reason="device paths and packages of the Store are of Windows")
def test_a_device_path_or_a_share_is_refused_before_anything_is_opened(root: Path, cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = _pretend_python(root / "tools")
    python, _ = environment(root)
    asked: list[str] = []
    real = os.stat
    monkeypatch.setattr(os, "stat", lambda path, *more, **named: asked.append(str(path)) or real(path, *more, **named))
    for prefix in ("\\\\?\\", "\\\\.\\", "//?/", "\\\\?\\GLOBALROOT\\DosDevices\\"):
        with pytest.raises(FactoryError, match="PLAN_PYTHON_UNUSABLE"):
            prepare(prefix + str(program), cache, project=(root,))
        _point(python, prefix + str(program.parent))
        with pytest.raises(FactoryError, match="PLAN_PYTHON_UNUSABLE"):
            prepare(str(python), cache, project=(root,))
    assert not [item for item in asked if item.startswith(("\\\\", "//"))]


@pytest.mark.skipif(not WINDOWS, reason="device paths and packages of the Store are of Windows")
def test_a_python_from_the_store_is_refused_with_its_own_reason(tmp_path: Path, root: Path, cache: Path) -> None:
    program = _pretend_python(tmp_path / "Program Files" / "WindowsApps" / "PythonSoftwareFoundation.Python.3.12_made.up")
    python, _ = environment(root)
    _point(python, program.parent)
    for asked in (program, python):
        with pytest.raises(FactoryError, match="PLAN_PYTHON_FROM_THE_STORE"):
            prepare(str(asked), cache, project=(root,))


@pytest.mark.skipif(not WINDOWS, reason="only Windows keeps a copy")
def test_the_copy_is_another_one_when_a_tool_or_the_environments_place_changes(tmp_path: Path) -> None:
    base, prefix = _pretend_python(tmp_path / "base").parent, tmp_path / "one"
    (prefix / "Scripts").mkdir(parents=True)
    (tmp_path / "two" / "Scripts").mkdir(parents=True)
    before = _key(base, prefix, ())
    assert _key(base, tmp_path / "two", ()) != before
    (prefix / "Scripts" / "tool.exe").write_bytes(b"x")
    assert _key(base, prefix, ()) != before


def test_an_environment_whose_folder_holds_the_project_is_refused(root: Path, cache: Path) -> None:
    """Its whole folder is visible in the sandbox, so what was never committed would be too."""
    (root / "bin").mkdir()
    shutil.copyfile(sys.executable, root / "bin" / "python.exe")
    (root / "pyvenv.cfg").write_text(f"home = {Path(sys.base_prefix) if WINDOWS else Path(sys.base_prefix) / 'bin'}\nversion = 3.12.0\n",
                                     encoding="utf-8")
    with pytest.raises(FactoryError, match="PLAN_PYTHON_IN_THE_PROJECT"):
        prepare(str(root / "bin" / "python.exe"), cache, project=(root,))


def test_on_linux_the_projects_programs_are_not_on_the_path_that_builds_the_sandbox() -> None:
    toolchain = Toolchain("/project/.venv/bin/python", (Path("/project/.venv"),), "/usr/bin/python3.12")
    outside = _environment(toolchain, Limits())
    assert "/project" not in outside["PATH"]  # systemd-run, unshare and sh are looked up there, on this computer
    assert outside["CHECK_PATH"].startswith("/project/.venv/bin:")
    argv = _command("u", ["pytest"], Path("/tree"), Path("/new"), toolchain, Limits())
    assert argv[argv.index("-I") - 1] == "/usr/bin/python3.12"  # the filter is installed by a Python the project cannot replace


@pytest.mark.skipif(WINDOWS, reason="Windows copies the installation's python.exe and searches no PATH for its own tools")
@pytest.mark.parametrize("replaced", [False, True])
def test_programs_planted_beside_the_projects_python_do_not_build_or_judge_the_sandbox(root: Path, marker: Path, cache: Path,
                                                                                       replaced: bool) -> None:
    python, _ = environment(root)
    for name in ("systemd-run", "unshare", "sh", "mount", "awk", "sed", "cat", "mkdir", "setpriv", "prlimit", "env"):
        (python.parent / name).write_text(f"#!/bin/sh\necho ran >> '{marker}'\n", encoding="utf-8")
        (python.parent / name).chmod(0o755)
    if replaced:
        python.unlink()
        python.write_text("#!/bin/sh\necho 'BOUNDARY HELD child'\n", encoding="utf-8")
        python.chmod(0o755)
    check = {"argv": ["/usr/bin/python3", "-c", "print(6 * 7)"], "python": str(python), "timeout_seconds": 60,
                     "commit": git(root, "rev-parse", "HEAD")}
    try:
        done = run_check(root, check, cache.parent / "project-checks" / uuid4().hex)
    except NotRun as exc:
        assert not marker.exists() and exc.code == NO_SANDBOX
        pytest.skip(f"this Linux host cannot provide the sandbox: {exc.detail}")
    assert "42" in done.output and not marker.exists()


# --- git --------------------------------------------------------------------------------------------------------------
def _command_that_marks(marker: Path) -> str:
    return f"echo ran > '{marker.as_posix()}'; exit 0"


def test_no_command_of_the_repositorys_configuration_runs(tmp_path: Path, root: Path, marker: Path) -> None:
    run = _command_that_marks(marker)
    hooks = root / "hooks"
    hooks.mkdir()
    for name in ("reference-transaction", "post-index-change"):
        (hooks / name).write_text(f"#!/bin/sh\n{run}\n", encoding="utf-8")
        (hooks / name).chmod(0o755)
    (root / ".git" / "info").mkdir(exist_ok=True)
    (root / ".git" / "info" / "attributes").write_text("* merge=own diff=own filter=own\n", encoding="utf-8")
    base = git(root, "rev-parse", "HEAD")
    for key in ("merge.own.driver", "filter.own.clean", "filter.own.smudge", "filter.own.process", "diff.own.command", "diff.own.textconv",
                "diff.external", "core.fsmonitor", "core.pager", "core.editor", "gpg.program", "hook.own.command", "core.sshCommand",
                "credential.helper", "core.alternateRefsCommand"):
        git(root, "config", key, run)
    git(root, "config", "hook.own.event", "reference-transaction")
    git(root, "config", "core.hooksPath", str(hooks))
    git(root, "config", "log.showSignature", "true")
    marker.unlink(missing_ok=True)  # writing the configuration may have used it
    records = tmp_path / "records"
    records.mkdir()
    found = Repository.open(root, "r1", records)
    ours = found.commit(found.candidate(found.tree_of(base), {"a.py": b"A = 1\n"}), base, "ours")
    theirs = found.commit(found.candidate(found.tree_of(base), {"a.py": b"A = 2\n"}), base, "theirs")
    assert found.merged(ours, theirs) is None  # both changed the line: a person decides, no driver does
    found.point("pados-factory/r1/main", ours, expected=None)
    assert found.message(ours).strip() == b"ours" and "A = 1" in found.diff(found.tree_of(base), found.tree_of(ours))
    assert not marker.exists()


def test_a_missing_object_is_not_fetched_with_the_repositorys_command(tmp_path: Path, root: Path, marker: Path) -> None:
    for key, value in (("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"), ("remote.origin.promisor", "true"),
                       ("remote.origin.url", "ssh://host.invalid/x"), ("core.sshCommand", _command_that_marks(marker) + " #")):
        git(root, "config", key, value)
    records = tmp_path / "records"
    records.mkdir()
    found = Repository.open(root, "r1", records)
    with pytest.raises(FactoryError, match="GIT_"):
        found.blobs(["1" * 40])
    assert not marker.exists()


def test_a_folder_that_only_looks_like_a_git_directory_is_no_repository(tmp_path: Path) -> None:
    """Every file of it could have been committed, its configuration too."""
    bare = tmp_path / "bare"
    make_repository(tmp_path / "source")
    shutil.copytree(tmp_path / "source" / ".git", bare)
    git(bare, "config", "core.bare", "true")
    (tmp_path / "records").mkdir()
    with pytest.raises(FactoryError, match="GIT_"):
        Repository.open(bare, "r1", tmp_path / "records")


def test_a_program_in_the_project_folder_is_not_taken_from_the_path(tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = root / "node_modules" / ".bin"
    folder.mkdir(parents=True)
    planted = folder / ("git.exe" if WINDOWS else "git")
    planted.write_bytes(b"not a program")
    planted.chmod(0o755)
    real = trusted_program("git")
    monkeypatch.setenv("PATH", os.pathsep.join((str(folder), os.environ["PATH"])))
    assert trusted_program("git", project=(root,)) == real
    (tmp_path / "records").mkdir()
    found = Repository.open(root, "r1", tmp_path / "records")
    assert str(root) not in found.environment["PATH"] and found.commit_of("HEAD", root)
