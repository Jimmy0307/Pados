# SPDX-License-Identifier: AGPL-3.0-only
"""What lies behind a junction is not part of a folder. os.walk and Path.rglob of Python 3.12 go into junctions, also when links are not to be
followed; every account can make one, and a project can bring one."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import pytest

from pados.corpus import operator
from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox import toolchain
from pados.dev_factory.tree import Repository
from pados.execution import contained_program
from pados.identity import long_paths
from pados.packs.document_intelligence import engine_bundle
from pados.project_knowledge import upload_marks
from pados.packs.ocr import engines
from pados.project_knowledge import upload_marks
from pados.release import package
from pados.release.supply_chain import SupplyChainError, deterministic_tar_gz
from pados.retrieval import indexer
from pados.worker.probes import markdown_references

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="junctions are a kind of link of Windows")


def _junction(at: Path, target: Path) -> None:
    import _winapi

    at.parent.mkdir(parents=True, exist_ok=True)
    _winapi.CreateJunction(str(target), str(at))


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A folder of the person that belongs to no project."""
    folder = tmp_path / "outside"
    folder.mkdir()
    for name, content in (("letter.md", "[private](gone.md)"), ("letter.py", "PRIVATE = 1"), ("letter.txt", "private")):
        (folder / name).write_text(content, encoding="utf-8")
    return folder


@pytest.fixture
def project(tmp_path: Path, outside: Path) -> Path:
    """Its own two files, and a junction to the folder outside in ``docs/link``."""
    folder = tmp_path / "project"
    (folder / "docs").mkdir(parents=True)
    (folder / "own.md").write_text("[here](docs/own.md)", encoding="utf-8")
    (folder / "docs" / "own.md").write_text("own", encoding="utf-8")
    _junction(folder / "docs" / "link", outside)
    return folder


def _all(folder: Path) -> set[str]:
    return {path.name for path in folder.iterdir()}


def test_the_walk_names_no_junction_and_does_not_go_in(project: Path) -> None:
    _junction(project / "itself", project)
    found = [(Path(here).relative_to(project).as_posix(), sorted(folders), sorted(files)) for here, folders, files in long_paths.walk(project)]
    assert found == [(".", ["docs"], ["own.md"]), ("docs", [], ["own.md"])]


@pytest.mark.parametrize("name", ["link", "__pycache__"])
def test_the_engine_deletes_no_caches_outside_its_folder(tmp_path: Path, name: str) -> None:
    person = tmp_path / "person"
    (person / "__pycache__").mkdir(parents=True)
    (person / "__pycache__" / "mine.pyc").write_bytes(b"x")
    _junction(tmp_path / "engine" / "numpy" / name, person)
    with pytest.raises(engine_bundle.EngineError, match="ENGINE_FILES_CHANGED"):
        engine_bundle.activate(tmp_path / "engine", "0" * 64)
    assert (person / "__pycache__" / "mine.pyc").is_file()


def _engine(at: Path) -> str:
    """An installed engine with a cache that Python left in it; its digest."""
    (at / "numpy" / "__pycache__").mkdir(parents=True)
    (at / "numpy" / "one.py").write_text("ONE = 1", encoding="utf-8")
    (at / "numpy" / "__pycache__" / "one.pyc").write_bytes(b"x")
    return engine_bundle.tree_state(at).digest


@pytest.mark.parametrize("moved", [False, True])
def test_only_what_is_proven_to_be_the_engine_loses_its_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved: bool) -> None:
    """The folder itself may be a junction: a person can have moved the engine to another disk. Another folder keeps everything."""
    monkeypatch.setattr(engine_bundle, "MODULES", ())
    monkeypatch.setattr(sys, "path", list(sys.path))
    place, person = tmp_path / "disk" / "engine", tmp_path / "person"
    good, _ = _engine(place), _engine(person)
    (person / "numpy" / "mine.txt").write_text("mine", encoding="utf-8")
    wrong = tmp_path / "wrong"
    _junction(wrong, person)
    with pytest.raises(engine_bundle.EngineError, match="ENGINE_FILES_CHANGED"):
        engine_bundle.activate(wrong, good)
    assert (person / "numpy" / "__pycache__" / "one.pyc").is_file()
    root = tmp_path / "engine" if moved else place
    if moved:
        _junction(root, place)
    engine_bundle.activate(root, good)
    assert engine_bundle.active(root) and not (place / "numpy" / "__pycache__").exists() and (place / "numpy" / "one.py").is_file()


def test_the_engine_with_a_junction_for_a_cache_is_refused(tmp_path: Path, outside: Path) -> None:
    good = _engine(tmp_path / "engine")
    _junction(tmp_path / "engine" / "__pycache__", outside)
    with pytest.raises(engine_bundle.EngineError, match="ENGINE_FILES_CHANGED"):
        engine_bundle.activate(tmp_path / "engine", good)
    assert _all(outside) == {"letter.md", "letter.py", "letter.txt"}


def test_the_data_of_the_ocr_engine_is_copied_and_nothing_beside_it(tmp_path: Path, outside: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every container may read the copy. ``tessdata`` and ``configs`` may be junctions: large data is often moved to another disk."""
    monkeypatch.setattr(contained_program, "cache_folder", lambda: tmp_path / "cache")
    program, data = tmp_path / "engine" / "tesseract.exe", tmp_path / "disk" / "tessdata"
    program.parent.mkdir()
    program.write_bytes(b"MZ")
    data.mkdir(parents=True)
    (data / "eng.traineddata").write_bytes(b"eng")
    (outside / "tsv").write_text("tessedit_create_tsv 1", encoding="utf-8")
    _junction(data / "configs", outside)
    _junction(program.parent / "tessdata", data)
    argv = engines._contained_tesseract(engines.TesseractConfig(executable=program, engine_version="5"), ["eng"])
    copy = Path(argv[0]).parent / argv[argv.index("--tessdata-dir") + 1]
    assert argv[-1] == "tsv"
    assert {path.relative_to(copy.resolve()).as_posix() for path in copy.resolve().rglob("*") if path.is_file()} == {
        "eng.traineddata", "configs/tsv", contained_program._CONTENTS}


def test_the_index_of_a_project_has_no_file_from_outside(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(indexer, "_validate_repository_root", lambda session, *, project_id, root: root)
    monkeypatch.setattr(indexer, "index_file", lambda session, *, project_id, root, path: path.relative_to(root).as_posix())
    session: Any = None
    assert indexer.index_repository(session, project_id="one", root=project) == ["docs/own.md", "own.md"]


def test_the_check_of_references_reads_no_file_outside(project: Path) -> None:
    outcome, report = markdown_references.check(project)
    assert outcome == "COMPLETE" and report == {"files_checked": 2, "references_checked": 1, "broken": []}


def test_the_program_copy_for_the_workers_has_no_file_from_outside(project: Path) -> None:
    """Every container may read it."""
    assert [place for place, _ in contained_program._files(project, "Lib/x")] == ["Lib/x/own.md", "Lib/x/docs/own.md"]


def test_a_release_has_no_file_from_outside(project: Path) -> None:
    manifest = {"include_roots": ["project"], "include_files": [], "exclude_patterns": []}
    found = [path.relative_to(project).as_posix() for path in package._candidate_paths(project.parent, manifest)]
    assert found == ["docs/own.md", "own.md"]
    with pytest.raises(SupplyChainError, match="BUNDLE_SYMLINK_REJECTED"):
        deterministic_tar_gz(project, prefix="web", mtime=0)
    os.rmdir(project / "docs" / "link")
    with tarfile.open(fileobj=io.BytesIO(deterministic_tar_gz(project, prefix="web", mtime=0))) as archive:
        assert archive.getnames() == ["web/docs", "web/docs/own.md", "web/own.md"]


@pytest.mark.parametrize("given", [{"include_roots": ["docs"]}, {"include_roots": ["docs/inner"]}, {"include_files": ["docs/letter.md"]}])
def test_a_release_whose_named_place_is_a_junction_is_refused(tmp_path: Path, outside: Path, monkeypatch: pytest.MonkeyPatch,
                                                              given: dict[str, list[str]]) -> None:
    (outside / "inner").mkdir()
    (outside / "inner" / "letter.md").write_text("private", encoding="utf-8")
    _junction(tmp_path / "source" / "docs", outside)
    manifest = {"include_roots": [], "include_files": [], "exclude_patterns": [], "required_paths": [], "artifact_name": "r.zip", **given}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(package, "_scan_secret", lambda path: pytest.fail(f"read {path.name}"))
    with pytest.raises(ValueError, match="link in the project: docs"):
        package.build_release(tmp_path / "source", output_path=tmp_path / "r.zip", manifest_path=tmp_path / "manifest.json")
    assert not (tmp_path / "r.zip").exists()


def test_a_reviewed_batch_with_a_junction_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty one, too: files that come there later were never reviewed."""
    monkeypatch.setattr(operator, "_batch_root", lambda config, manifest: tmp_path / "batch")
    (tmp_path / "empty").mkdir()
    _junction(tmp_path / "batch" / "link", tmp_path / "empty")
    config: Any = None
    with pytest.raises(operator.OperatorError) as refused:
        operator._assert_batch_tree(config, {"files": []})
    assert refused.value.code == "SYMLINK_REPARSE_ESCAPE"


def _git(at: Path, *words: str) -> None:
    subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.invalid", *words], cwd=at, check=True, capture_output=True)


def test_an_exported_candidate_is_not_proven_through_a_junction(tmp_path: Path, outside: Path) -> None:
    """With the same content, too: whoever has the folder outside could change it after the proof."""
    source, export, same = tmp_path / "source", tmp_path / "export", tmp_path / "same"
    (source / "src").mkdir(parents=True)
    (source / "src" / "a.py").write_bytes(b"a = 1\n")
    _git(source, "init", "-q")
    _git(source, "add", ".")
    _git(source, "commit", "-qm", "x")
    for folder in (export, tmp_path / "records"):
        folder.mkdir()
    repository = Repository.open(source, "run", tmp_path / "records")
    tree = repository.tree_of(repository.commit_of("HEAD", source))
    assert repository.export(tree, export).manifest == repository.verified(tree, export)
    (export / "src").rename(same)
    _junction(export / "src", same)
    with pytest.raises(FactoryError, match="EXPORT_NOT_THE_CANDIDATE"):
        repository.verified(tree, export)
    assert not repository.unchanged(tree, export)
    os.rmdir(export / "src")
    shutil.copytree(same, export / "src")
    empty = tmp_path / "empty"
    empty.mkdir()
    for target in (outside, empty):
        _junction(export / "more", target)
        with pytest.raises(FactoryError, match="EXPORT_NOT_THE_CANDIDATE"):
            repository.verified(tree, export)
        os.rmdir(export / "more")


def test_the_python_for_the_sandbox_takes_nothing_from_outside(tmp_path: Path, outside: Path) -> None:
    base, prefix = tmp_path / "base", tmp_path / "environment"
    packages = prefix / "Lib" / "site-packages"
    for folder in (base / "DLLs", base / "Lib", packages):
        folder.mkdir(parents=True)
    (base / "python.exe").write_bytes(b"MZ")
    _junction(packages / "link", outside)
    with pytest.raises(FactoryError, match="PLAN_PYTHON_LINKS_OUTSIDE"):
        toolchain._copy(base, prefix, (packages,), tmp_path / "refused")
    assert not list((tmp_path / "refused").rglob("letter*"))
    os.rmdir(packages / "link")
    copy = tmp_path / "copy"
    toolchain._copy(base, prefix, (packages,), copy)
    toolchain._record(copy).write_text(json.dumps(toolchain._files(copy)), encoding="utf-8")
    assert toolchain._sound(copy)
    _junction(copy / "Lib" / "link", outside)
    assert not toolchain._sound(copy)
    assert _all(outside) == {"letter.md", "letter.py", "letter.txt"}


def test_copies_of_uploads_behind_a_link_are_not_looked_at(tmp_path: Path) -> None:
    """They can be of another installation whose database has the same name."""
    outside, job, asked = tmp_path / "outside", "11111111-1111-4111-8111-111111111111", []
    outside.mkdir()
    (outside / f"{job}{upload_marks.SUFFIX}").write_text("a" * 64, encoding="ascii")
    _junction(tmp_path / "knowledge-imports", outside)
    upload_marks.clean_up(tmp_path / "knowledge-imports", "a" * 64, lambda found: bool(asked.append(found)) or True)
    assert asked == [] and [path.name for path in outside.iterdir()] == [f"{job}{upload_marks.SUFFIX}"]
    upload_marks.clean_up(outside, "a" * 64, lambda found: bool(asked.append(found)) or True)
    assert [str(found) for found in asked] == [job] and not list(outside.iterdir())
