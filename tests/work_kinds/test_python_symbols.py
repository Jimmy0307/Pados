# SPDX-License-Identifier: AGPL-3.0-only
"""The kind that lists what Python files define: run as the worker runs it, with the project folder as its place."""
from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
from typing import Any

import pytest

from pados.packs.files import python_outline
from pados.work_kinds import inputs, registry
from pados.work_kinds.inputs import InputRefused
from pados.worker.command import run_registered_command
from pados.worker.schemas import CommandInvocation

SOURCE = '"""Module."""\nimport os\nfrom a.b import c\n\nclass Box:\n    """A box."""\n    def open(self):\n        raise SystemExit("this must never run")\n\nraise SystemExit("nor this")\n'


def ran(project: Path, job: Path, **values: str) -> tuple[dict[str, Any], dict[str, Any]]:
    job.mkdir()
    (job / "inputs.json").write_text(json.dumps({"title": "Outline", "text": "", "documents": {},
                                                 "values": {"language": "en", **values}}), encoding="utf-8")
    done = run_registered_command(CommandInvocation(
        command_id="kind_python_symbols", arguments={}, working_directory=project, environment={}, timeout_seconds=60,
        job_folder=job), project_root=project)
    assert done["status"] == "SUCCEEDED", done
    return json.loads(str(done["stdout"])), json.loads(str(done["stderr"]))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / ".venv").mkdir()
    (root / ".venv" / "hidden.py").write_text("x = 1", encoding="utf-8")
    (root / "src" / "box.py").write_text(SOURCE, encoding="utf-8")
    (root / "top.py").write_text("async def go(): ...\n", encoding="utf-8")
    return root


def test_the_whole_project_is_read_and_nothing_runs(project: Path, tmp_path: Path) -> None:
    outcome, report = ran(project, tmp_path / "job")
    assert outcome["outcome"] == "COMPLETE" and report["files_read"] == 2 and report["symbols"] == 3
    made = tmp_path / "job" / "outputs"
    rows = list(csv.DictReader(io.StringIO((made / "python-symbols.csv").read_text(encoding="utf-8-sig"))))
    assert [(row["path"], row["name"], row["kind"], row["line"]) for row in rows] == [
        ("top.py", "go", "async function", "1"), ("src/box.py", "Box", "class", "5"), ("src/box.py", "Box.open", "function", "7")]
    text = (made / "python-symbols.md").read_text(encoding="utf-8")
    assert "a.b" in text and "hidden" not in text and str(tmp_path) not in text


def test_a_file_that_is_not_python_is_named_and_the_result_is_partial(project: Path, tmp_path: Path) -> None:
    (project / "src" / "broken.py").write_text("def (", encoding="utf-8")
    outcome, report = ran(project, tmp_path / "job", paths="src")
    assert outcome["outcome"] == "PARTIAL" and report["files_not_read"] == 1
    assert "CODE\\_NOT\\_PARSEABLE" in (tmp_path / "job" / "outputs" / "python-symbols.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(("paths", "code"), [("nowhere", "PROJECT_PATH_NOT_FOUND"), ("empty", "PYTHON_FILES_NOT_FOUND")])
def test_what_is_not_there_is_said(project: Path, tmp_path: Path, paths: str, code: str) -> None:
    (project / "empty").mkdir()
    outcome, report = ran(project, tmp_path / "job", paths=paths)
    assert outcome["outcome"] == "UNRESOLVED" and report["error"] == code and report["files"] == []


@pytest.mark.parametrize("path", ["../other", "/etc", "C:/x", "src/../../x", "..\\x"])
def test_a_place_outside_the_project_is_refused_when_asked(path: str) -> None:
    kind = registry.work_kind("PYTHON_SYMBOLS")
    assert kind is not None
    with pytest.raises(InputRefused, match="PROJECT_PATH_INVALID"):
        inputs.clean(kind, {"paths": path, "language": "en"})


def test_a_link_out_of_the_project_is_not_followed(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("def secret(): ...\n", encoding="utf-8")
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(project / "linked"))
    else:
        (project / "linked").symlink_to(outside, target_is_directory=True)
    outcome, report = ran(project, tmp_path / "all")
    assert outcome["outcome"] == "COMPLETE" and report["files_read"] == 2
    outcome, report = ran(project, tmp_path / "named", paths="linked")
    assert outcome["outcome"] == "UNRESOLVED" and report["error"] == "PROJECT_PATH_INVALID"


def test_too_many_files_are_refused(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(python_outline, "FILES_MAX", 1)
    with pytest.raises(python_outline.ToolRefused, match="PYTHON_FILES_TOO_MANY"):
        python_outline.python_files(project, (".",))


def test_a_second_name_of_a_file_outside_is_named_and_not_read(project: Path, tmp_path: Path) -> None:
    (tmp_path / "private.py").write_text("def very_private(): ...\n", encoding="utf-8")
    os.link(tmp_path / "private.py", project / "alias.py")
    outcome, report = ran(project, tmp_path / "job")
    assert outcome["outcome"] == "PARTIAL" and (report["files_read"], report["files_not_read"]) == (2, 1)
    outputs = tmp_path / "job" / "outputs"
    text = (outputs / "python-symbols.md").read_text(encoding="utf-8")
    assert "alias.py" in text and "hard link" in text and "very" not in text
    assert "very_private" not in (outputs / "python-symbols.csv").read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("what", ["file", "folder"])
def test_what_is_exchanged_for_something_outside_before_it_is_opened_is_not_read(
        project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "box.py").write_text("def very_private(): ...\n", encoding="utf-8")
    source, real = project / "src" / "box.py", io.open

    def exchanged(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path) == source and not (tmp_path / "old").exists():
            if what == "file":
                source.rename(tmp_path / "old")
                (outside / "box.py").rename(source)
            else:
                source.parent.rename(tmp_path / "old")
                if os.name == "nt":
                    import _winapi

                    _winapi.CreateJunction(str(outside), str(source.parent))
                else:
                    source.parent.symlink_to(outside, target_is_directory=True)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(io, "open", exchanged)
    monkeypatch.setattr("builtins.open", exchanged)
    [outline] = python_outline.outlines(project, [source])
    assert outline.problem == "FILE_IS_A_LINK" and outline.symbols == ()
