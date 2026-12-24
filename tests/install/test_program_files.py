# SPDX-License-Identifier: AGPL-3.0-only
"""An own build of an LGPL library can be used although every start compares the program with its list."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from pados.install import program_files
from pados.install.local_postgres import Component

LIBRARY, MODULE = "postgres/bin/libintl-9.dll", "package/runtime/python/Lib/site-packages/psycopg/pq.py"


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    contents = {LIBRARY: b"library", MODULE: b"module", "node/node.exe": b"node"}
    for name, content in contents.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(content)
    inner = MODULE.removeprefix(program_files.RUNTIME)
    each = {inner: [6, _digest(b"module")]}
    digest = _digest(f"{inner}\0006\0{each[inner][1]}\n".encode())
    manifest = tmp_path / program_files.MANIFEST
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"files": {"count": 1, "bytes": 6, "digest": digest, "each": each}}), encoding="utf-8")
    contents[program_files.MANIFEST] = manifest.read_bytes()
    component = json.dumps({"postgresql": {"version": "18.7"}, "files": {"digest": "0" * 64}}).encode()
    (tmp_path / program_files.COMPONENT).write_bytes(component)
    contents[program_files.COMPONENT] = component
    rows = [f"{_digest(content)} {len(content)} - {name}" for name, content in sorted(contents.items())]
    body = "".join(f"{line}\n" for line in ("pados-files 1", "system kernel32.dll", *rows))
    (tmp_path / program_files.LIST).write_text(f"{body}end {_digest(body.encode())}\n", encoding="utf-8", newline="\n")
    return tmp_path


def _wrong(root: Path) -> list[str]:
    body, _, end = (root / program_files.LIST).read_text(encoding="utf-8").rpartition("end ")
    assert end.strip() == _digest(body.encode()) and body.startswith("pados-files 1\nsystem kernel32.dll\n")
    rows = [line.split(" ", 3) for line in body.splitlines()[2:]]
    return [name for digest, size, _, name in rows if (int(size), digest) != program_files._state(root / name)]


def test_only_the_named_file_is_accepted(root: Path) -> None:
    (root / LIBRARY).write_bytes(b"own build")
    (root / "node/node.exe").write_bytes(b"damaged")
    assert len(_wrong(root)) == 2
    program_files.accept(root, LIBRARY)
    assert _wrong(root) == ["node/node.exe"]
    Component(root / "postgres").verify()  # the database checks its own files as well


def test_a_module_of_the_runtime_changes_the_digest_that_an_update_looks_at(root: Path) -> None:
    before = json.loads((root / program_files.MANIFEST).read_text(encoding="utf-8"))["files"]["digest"]
    (root / MODULE).write_bytes(b"own module")
    program_files.accept(root, MODULE)
    files = json.loads((root / program_files.MANIFEST).read_text(encoding="utf-8"))["files"]
    assert _wrong(root) == [] and files["digest"] != before and files["bytes"] == 10


@pytest.mark.parametrize("name", ["postgres/bin/new.dll", program_files.MANIFEST, "../outside.dll", program_files.LIST])
def test_other_files_are_not_accepted(root: Path, name: str) -> None:
    listed = (root / program_files.LIST).read_bytes()
    with pytest.raises(program_files.ProgramFilesError):
        program_files.accept(root, name)
    assert (root / program_files.LIST).read_bytes() == listed
