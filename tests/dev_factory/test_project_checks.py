# SPDX-License-Identifier: AGPL-3.0-only
"""A project's own checks as a kind of work: only what the owner registered, only in the real sandbox. Nothing is mocked
except where a test says that this computer has no sandbox."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from factory_support import git, make_repository

from pados.dev_factory.project_checks import sandboxed
from pados.dev_factory.project_checks.sandboxed import NotRun, prove, run_check
from pados.dev_factory.sandbox import SandboxUnavailable
from pados.enterprise.classification import DataClassification
from pados.work_kinds import inputs, registry
from pados.work_kinds.inputs import InputRefused
from pados.work_kinds.project_checks import CheckError, ProjectCheckStore, RegisteredChecks, check_of
from pados.worker.command import run_registered_command
from pados.worker.schemas import CommandInvocation

PYTHON = str(getattr(sys, "_base_executable", sys.executable)) if sys.platform == "win32" else sys.executable
PROJECT = str(uuid4())
TEST = """import pathlib, socket, sys
print("ran in the sandbox", (pathlib.Path("a.py")).read_text().strip(), sys.argv[1:])
try:
    socket.create_connection(("1.1.1.1", 443), 2); print("NETWORK")
except OSError:
    print("no network")
if "fail" in sys.argv: sys.exit(3)
if "change" in sys.argv: pathlib.Path("a.py").write_text("A = 9")
if "hang" in sys.argv: import time; time.sleep(60)
"""


@pytest.fixture(scope="session")
def home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.getbasetemp().parent  # where the other sandbox tests keep their copy of Python


@pytest.fixture
def root(tmp_path: Path) -> Path:
    made = make_repository(tmp_path / "project")
    (made / "test_it.py").write_text(TEST, encoding="utf-8")
    git(made, "add", "--all")
    git(made, "commit", "--quiet", "-m", "test")
    (made / "a.py").write_text("A = 'not committed'", encoding="utf-8")
    return made


@pytest.fixture
def area(home: Path) -> Path:
    return home / "project-checks" / uuid4().hex


def command(*arguments: str, **change: Any) -> dict[str, Any]:
    return {"argv": ["{python}", "-I", "test_it.py", *arguments], "python": PYTHON, "timeout_seconds": 60, **change}


def run_or_skip(root: Path, check: dict[str, Any], area: Path) -> sandboxed.Checked:
    try:
        return run_check(root, {"commit": git(root, "rev-parse", "HEAD"), **check}, area)
    except NotRun as exc:
        if exc.code == sandboxed.NO_SANDBOX and sys.platform != "win32":
            pytest.skip(f"this Linux host cannot provide the sandbox: {exc.detail}")
        raise


def test_the_committed_files_are_checked_without_a_network(root: Path, area: Path) -> None:
    done = run_or_skip(root, command("; echo $HOME", "&& exit 1"), area)
    assert done.passed and done.commit == git(root, "rev-parse", "HEAD")
    assert "ran in the sandbox A = 0" in done.output and "no network" in done.output  # not the file that was not committed
    assert "['; echo $HOME', '&& exit 1']" in done.output  # no shell read the arguments
    assert not (area / "work").exists() and (root / "a.py").read_text(encoding="utf-8") == "A = 'not committed'"


@pytest.mark.parametrize(("how", "exit_code", "stopped", "unchanged"), [
    ("fail", 3, None, True), ("change", 0, None, False), ("hang", None, "TIMEOUT", True)])
def test_a_check_that_does_not_pass_says_how(root: Path, area: Path, how: str, exit_code: int | None, stopped: str | None,
                                             unchanged: bool) -> None:
    done = run_or_skip(root, command(how, timeout_seconds=8), area)
    assert (done.exit_code, done.stopped, done.sources_unchanged, done.passed) == (exit_code, stopped, unchanged, False)


def test_without_a_sandbox_nothing_runs(root: Path, area: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[object] = []

    class NoSandbox:
        def __init__(self, *_: object) -> None: ...
        def __enter__(self) -> NoSandbox:
            raise SandboxUnavailable("SANDBOX_TOOLS_MISSING")
        def __exit__(self, *_: object) -> None: ...
        def run(self, *found: object, **_: object) -> None:
            ran.append(found)

    monkeypatch.setattr(sandboxed, "Sandbox", NoSandbox)
    with pytest.raises(NotRun, match="PROJECT_CHECK_NO_SANDBOX") as refused:
        run_check(root, command(commit=git(root, "rev-parse", "HEAD")), area)
    assert refused.value.detail == "SANDBOX_TOOLS_MISSING" and ran == []


def test_a_folder_without_git_and_an_unknown_program_are_refused(root: Path, tmp_path: Path, area: Path) -> None:
    (tmp_path / "plain").mkdir()
    (root / "below").mkdir()
    for place in (tmp_path / "plain", root / "below"):
        with pytest.raises(NotRun, match="PROJECT_CHECK_NEEDS_GIT"):
            prove(place, PYTHON, area)
    with pytest.raises(NotRun, match="PROJECT_CHECK_PROGRAM_NOT_USABLE"):
        prove(root, str(tmp_path / "no-python"), area)


# --- registration and binding -----------------------------------------------------------------------------------------
def registered(tmp_path: Path, home: Path, *arguments: str) -> RegisteredChecks:
    checks = RegisteredChecks(tmp_path / "checks.json", home / "project-checks")
    checks.store.put(PROJECT, check_of(name="tests", argv=("{python}", "-I", "test_it.py", *arguments), python=PYTHON, timeout_seconds=60))
    return checks


def bound(checks: RegisteredChecks | None, name: str = "tests") -> dict[str, Any]:
    kind = registry.work_kind("PROJECT_CHECK")
    assert kind is not None
    return inputs.bind(kind, {"check": name, "language": "en"}, project_id=PROJECT, level=lambda: DataClassification.INTERNAL,
                       reader=None, checks=checks)  # type: ignore[arg-type]


def at_commit(values: dict[str, Any], commit: str = "0" * 40) -> dict[str, Any]:
    """The values as an approval holds them (``launch.fixed``)."""
    return {**values, inputs.REGISTERED: {"check": {**values[inputs.REGISTERED]["check"], "commit": commit}}}


def body(values: dict[str, Any]) -> str:
    kind = registry.work_kind("PROJECT_CHECK")
    assert kind is not None
    return json.dumps({"work": {"steps": {"1": {
        "kind": kind.kind_id, "kind_version": kind.version, "title": "Tests", "text": "", "values": values,
        "digest": inputs.digest(kind.kind_id, values)}}}})


def job_input(tmp_path: Path, values: dict[str, Any], checks: RegisteredChecks) -> dict[str, Any]:
    folder = tmp_path / uuid4().hex
    folder.mkdir()
    path = inputs.write_job_inputs(folder, body(values), 1, project_id=PROJECT, level=DataClassification.INTERNAL,
                                   reader=lambda: None, checks=lambda: checks)  # type: ignore[arg-type,return-value]
    assert path is not None
    return {"folder": folder, **json.loads(path.read_text(encoding="utf-8"))}


def test_the_request_freezes_the_exact_command_and_shows_it(tmp_path: Path, home: Path) -> None:
    checks = registered(tmp_path, home)
    values = bound(checks)
    kind = registry.work_kind("PROJECT_CHECK")
    assert kind is not None and PYTHON not in json.dumps(values)
    assert any('"{python}", "-I", "test_it.py"' in line and "60 seconds" in line for line in inputs.summary(kind, values))
    assert bound(checks, "tests") == values and inputs.raw_values(kind, values) == {"check": "tests", "language": "en"}
    for reader, name in ((checks, "other"), (None, "tests")):
        with pytest.raises(InputRefused, match="PROJECT_CHECK_NOT_REGISTERED"):
            bound(reader, name)
    assert "refused" not in job_input(tmp_path, at_commit(values), checks)


def test_the_approval_names_the_commit_and_a_later_commit_is_not_checked(root: Path, tmp_path: Path, home: Path) -> None:
    checks = registered(tmp_path, home)
    kind, values = registry.work_kind("PROJECT_CHECK"), bound(checks)
    assert kind is not None and kind.fixes is not None
    before = git(root, "rev-parse", "HEAD")
    assert kind.fixes(root) == {"commit": before}
    fixed = at_commit(values, before)
    assert any(before in line for line in inputs.summary(kind, fixed))
    given = job_input(tmp_path, fixed, checks)["values"]["check"]
    (root / "later.py").write_text("LATER = 1\n", encoding="utf-8")
    git(root, "add", "later.py")
    git(root, "commit", "--quiet", "-m", "later")
    with pytest.raises(NotRun, match="PROJECT_CHECK_CHANGED"):
        run_check(root, given, Path(given["area"]))
    assert job_input(tmp_path, values, checks)["refused"] == "PROJECT_CHECK_CHANGED"  # an approval without a commit


def test_a_command_changed_or_removed_after_the_approval_does_not_run(tmp_path: Path, home: Path) -> None:
    checks = registered(tmp_path, home)
    values = at_commit(bound(checks))
    registered(tmp_path, home, "fail")
    assert job_input(tmp_path, values, checks)["refused"] == "PROJECT_CHECK_CHANGED"
    checks.store.remove(PROJECT, "tests")
    assert job_input(tmp_path, values, checks)["refused"] == "PROJECT_CHECK_CHANGED"


def test_the_form_offers_the_names_of_this_project_only(tmp_path: Path, home: Path) -> None:
    kind = registry.work_kind("PROJECT_CHECK")
    assert kind is not None
    field = registry.kind_view(kind, registered(tmp_path, home).store.of_project(PROJECT))["inputs"][0]
    assert field["kind"] == "CHOICE" and [item["value"] for item in field["choices"]] == ["tests"]
    assert registry.kind_view(kind)["inputs"][0]["choices"] == [] and PYTHON not in json.dumps(field)


@pytest.mark.parametrize(("change", "code"), [
    ({"name": "My Tests"}, "PROJECT_CHECK_NAME_INVALID"), ({"argv": ("",)}, "PROJECT_CHECK_ARGUMENT_INVALID"),
    ({"argv": ("a\nb",)}, "PROJECT_CHECK_ARGUMENT_INVALID"), ({"python": "python"}, "PROJECT_CHECK_PYTHON_NOT_ABSOLUTE"),
    ({"timeout_seconds": 421}, "PROJECT_CHECK_ARGUMENT_INVALID")])
def test_what_can_not_be_registered(change: dict[str, Any], code: str) -> None:
    with pytest.raises(CheckError, match=code):
        check_of(**{"name": "tests", "argv": ("{python}",), "python": PYTHON, **change})


def test_a_damaged_file_offers_nothing(tmp_path: Path) -> None:
    (tmp_path / "checks.json").write_text('{"schema":"pados.project-checks.v1","projects":{"x":[]}}', encoding="utf-8")
    with pytest.raises(CheckError, match="PROJECT_CHECKS_FILE_INVALID"):
        ProjectCheckStore(tmp_path / "checks.json").of_project(PROJECT)


def test_the_step_runs_it_as_the_worker_does(root: Path, tmp_path: Path, home: Path) -> None:
    checks = registered(tmp_path, home)
    given = job_input(tmp_path, at_commit(bound(checks), git(root, "rev-parse", "HEAD")), checks)
    done = run_registered_command(CommandInvocation(
        command_id="kind_project_check", arguments={}, working_directory=root, environment={}, timeout_seconds=300,
        job_folder=given["folder"]), project_root=root)
    report = json.loads(str(done["stderr"]))
    if report.get("error") == "PROJECT_CHECK_NO_SANDBOX" and sys.platform != "win32":
        pytest.skip(str(report["where"]))
    assert json.loads(str(done["stdout"]))["outcome"] == "COMPLETE" and report["passed"] is True, report
    text = (given["folder"] / "outputs" / "check-report.md").read_text(encoding="utf-8")
    assert "**passed**" in text and report["commit"] in text and PYTHON not in text
