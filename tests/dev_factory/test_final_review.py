# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for the final independent review of the development factory (a different model provider)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest
from factory_support import Agents, edit, factory, git, make_repository, plan, task

from pados.dev_factory import process
from pados.dev_factory.cli import describe
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox import linux, toolchain
from pados.dev_factory.sandbox.base import SandboxUnavailable
from pados.dev_factory.sandbox.interpreter import Interpreter
from pados.dev_factory.tree import Repository

REWRITES = "import pathlib; pathlib.Path('a.py').write_text('A = 1  # what the check wanted')"


def test_a_check_that_changes_the_sources_it_tests_does_not_pass(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "repo")
    approved = plan(root, task("one", "a.py"), checks=[{"name": "compiles", "argv": ["{python}", "-c", REWRITES]}])
    run = factory(tmp_path, approved, Agents([edit("a.py", "A = 2\n")]))
    summary = run.advance()
    assert summary["decisions"], summary
    assert git(root, "show", f"{summary['branch']}:a.py") == "A = 0"  # nothing was accepted
    assert "changed the files" in str(run.journal.state()["tasks"]["one"]["problem"])


def test_files_a_check_only_adds_are_no_problem(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "repo")
    adds = "import pathlib; pathlib.Path('.cache').write_text('x')"
    approved = plan(root, task("one", "a.py"), checks=[{"name": "compiles", "argv": ["{python}", "-c", adds]}])
    assert not factory(tmp_path, approved, Agents([edit("a.py", "A = 2\n")])).advance()["decisions"]


def test_a_directory_inside_another_repository_is_refused(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "repo")
    (root / "nested").mkdir()
    with pytest.raises(FactoryError, match="^REPOSITORY_IS_NOT_THE_TOP_DIRECTORY$"):
        Repository.open(root / "nested", "r", tmp_path)
    git(root, "worktree", "add", "--quiet", str(tmp_path / "second"))
    assert Repository.open(tmp_path / "second", "r", tmp_path).git_dir == Repository.open(root, "r", tmp_path).git_dir


def test_the_approval_names_the_programs_and_a_run_uses_no_other(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repository(tmp_path / "repo")
    approved = plan(root, task("one", "a.py"))
    assert describe(approved)["programs"]["git"] == process.trusted_program("git")
    run = factory(tmp_path, approved, Agents([edit("a.py", "A = 2\n")]))
    planted = tmp_path / "planted"
    planted.mkdir()
    fake = planted / ("git.exe" if sys.platform == "win32" else "git")
    fake.write_bytes(b"x")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{planted}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(FactoryError, match="^PROGRAM_NOT_THE_APPROVED_ONE$"):
        run.advance()


def test_an_interpreter_whose_directory_holds_the_home_directory_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = Interpreter(Path(sys.base_prefix), Path(sys.executable), Path.home().parent, ())
    monkeypatch.setattr(toolchain, "locate", lambda _python, _project: found)
    with pytest.raises(FactoryError, match="^PLAN_PYTHON_EXPOSES_USER_FILES$"):
        toolchain.prepare(sys.executable, tmp_path, project=())


@pytest.mark.parametrize("hang", [False, True])
def test_a_program_that_leaves_its_process_group_still_ends_with_the_call(tmp_path: Path, hang: bool) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    late = "import os,time;open('pid','w').write(str(os.getpid()));time.sleep(120)"
    code = (f"import os,subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c',{late!r}],start_new_session=True,close_fds=True)\n"
            f"while not (os.path.exists('pid') and open('pid').read()): time.sleep(0.02)\ntime.sleep({60 if hang else 0})")
    other = psutil.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # a child of the caller, not of the call
    try:
        process.bounded([sys.executable, "-c", code], cwd=tmp_path, env=dict(os.environ), data=b"", timeout=5, logs=logs)
        left = int((tmp_path / "pid").read_text())
        deadline = time.monotonic() + 5
        while psutil.pid_exists(left) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not psutil.pid_exists(left)
        assert other.is_running()
    finally:
        other.kill()
        other.wait(10)


def _link(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_repository_behind_a_link_is_refused(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "repo")
    _link(tmp_path / "link", tmp_path)
    with pytest.raises(FactoryError, match="^REPOSITORY_PATH_IS_A_LINK$"):
        Repository.open(tmp_path / "link" / "repo", "r", tmp_path)
    assert Repository.open(root, "r", tmp_path)


def test_a_directory_replaced_by_a_link_with_the_same_content_is_a_change(tmp_path: Path) -> None:
    root = make_repository(tmp_path / "repo")
    (root / "pkg").mkdir()
    (root / "pkg" / "b.py").write_bytes(b"B = 0\n")
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "package")
    repository, directory = Repository.open(root, "r", tmp_path), tmp_path / "export"
    directory.mkdir()
    tree = repository.tree_of("HEAD")
    repository.export(tree, directory)
    assert repository.unchanged(tree, directory)
    (directory / "pkg").rename(tmp_path / "elsewhere")
    _link(directory / "pkg", tmp_path / "elsewhere")
    assert not repository.unchanged(tree, directory)


def test_a_program_that_appears_after_the_approval_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repository(tmp_path / "repo")
    real = process.trusted_program

    def without_codex(name: str) -> str:
        if name == "codex":
            raise FactoryError("CODEX_NOT_INSTALLED")
        return real(name)

    monkeypatch.setattr(process, "trusted_program", without_codex)
    run = factory(tmp_path, plan(root, task("one", "a.py")), Agents([edit("a.py", "A = 2\n")]))
    monkeypatch.setattr(process, "trusted_program", lambda name: real("git") if name == "codex" else real(name))
    with pytest.raises(FactoryError, match="^PROGRAM_NOT_THE_APPROVED_ONE$"):
        run.advance()


def test_a_package_that_links_out_of_the_environment_is_not_copied_for_the_checks(tmp_path: Path) -> None:
    root, outside, target = tmp_path / "env", tmp_path / "private", tmp_path / "copy"
    (root / "package").mkdir(parents=True)
    outside.mkdir()
    (outside / "credential.txt").write_text("secret", encoding="utf-8")
    _link(root / "inner", root / "package")
    shutil.copytree(root, target / "first", ignore=toolchain._inside((root,)), copy_function=shutil.copyfile)
    _link(root / "package" / "data", outside)
    with pytest.raises(FactoryError, match="^PLAN_PYTHON_LINKS_OUTSIDE$"):
        shutil.copytree(root, target / "second", ignore=toolchain._inside((root,)), copy_function=shutil.copyfile)
    assert not list(target.rglob("credential.txt"))


def test_nothing_runs_until_the_scope_is_confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A process that is never seen in its own scope gets no permission to go on."""
    monkeypatch.setattr(linux, "SCOPE_SECONDS", 0.2)
    monkeypatch.setattr(linux, "_members", lambda _pid, _unit: None)
    waiting = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(7 if sys.stdin.readline() else 0)"], stdin=subprocess.PIPE)
    with pytest.raises(SandboxUnavailable, match="SANDBOX_SCOPE_NOT_CONFIRMED"):
        linux._admit(waiting, "unit")
    waiting.communicate()
    assert waiting.returncode == 0
