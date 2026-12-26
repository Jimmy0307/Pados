# SPDX-License-Identifier: AGPL-3.0-only
"""A result that is stored as a file keeps the document version it names."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from pados.project_knowledge import references
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.references import places_in_files, pair
from tests.windows_links import create_link_or_skip

EVIDENCE, DOCUMENT, DIGEST, OTHER = str(uuid4()), str(uuid4()), "ab" * 32, str(uuid4())
WANTED = {EVIDENCE, DIGEST, OTHER, pair(DOCUMENT, 1), pair(DOCUMENT, 2), pair(OTHER, 1)}


def test_results_and_logs_name_versions(tmp_path: Path) -> None:
    (tmp_path / "ab").mkdir()
    (tmp_path / "ab" / "result").write_text(json.dumps({"cites": [EVIDENCE.upper()], "from": f"sha256:{DIGEST}"}), encoding="utf-8")
    (tmp_path / "log.txt").write_text(f"read document {DOCUMENT}\n", encoding="utf-8")
    assert set(places_in_files([tmp_path, tmp_path / "missing"], WANTED)) == WANTED - {OTHER, pair(OTHER, 1)}
    assert set(places_in_files([tmp_path], set())) == set()


@pytest.mark.parametrize("before", range(0, 80, 7))
def test_a_name_between_two_blocks_is_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: int) -> None:
    monkeypatch.setattr(references, "_BLOCK", 80)
    (tmp_path / "large").write_text("." * before + f" {EVIDENCE} {DIGEST} " + "." * 200, encoding="utf-8")
    assert set(places_in_files([tmp_path], {EVIDENCE, DIGEST})) == {EVIDENCE, DIGEST}


@pytest.mark.parametrize("problem", ["too slow", "unreadable"])
def test_an_unfinished_search_is_not_a_no(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    (tmp_path / "result").write_text("nothing here", encoding="utf-8")

    def refuse(*_: Any) -> Any:
        raise PermissionError

    if problem == "too slow":
        monkeypatch.setattr(references, "SCAN_SECONDS", -1)
    else:
        monkeypatch.setattr(references, "_blocks", refuse)
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_REFERENCES_UNKNOWN"):
        places_in_files([tmp_path], WANTED)


def _never_read(monkeypatch: pytest.MonkeyPatch, forbidden: Path) -> list[bytes]:
    """What the search was given to read; the file outside must not be in it."""
    seen: list[bytes] = []
    real = references._blocks

    def listen(path: Path) -> Any:
        for block in real(path):
            seen.append(block)
            yield block

    monkeypatch.setattr(references, "_blocks", listen)
    assert forbidden.is_file()
    return seen


@pytest.mark.parametrize("directory", [False, True])
def test_a_link_out_of_the_stored_files_is_not_followed_and_not_a_no(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                     directory: bool) -> None:
    root, outside = tmp_path / "jobs", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "private.txt").write_text(f"someone else's notes {EVIDENCE}", encoding="utf-8")
    create_link_or_skip(outside if directory else outside / "private.txt", root / "link", directory=directory)
    seen = _never_read(monkeypatch, outside / "private.txt")
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_REFERENCES_UNKNOWN"):
        places_in_files([root], WANTED)
    assert seen == []


def test_a_file_that_becomes_a_link_after_it_was_listed_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulated on every system: the name leads to another file when it is opened than when it was looked at."""
    (tmp_path / "result").write_text("nothing here", encoding="utf-8")
    (tmp_path / "other").write_text(f"private {EVIDENCE}", encoding="utf-8")
    real = os.open
    monkeypatch.setattr(references.os, "open", lambda path, flags: real(tmp_path / "other", flags))
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_REFERENCES_UNKNOWN"):
        list(references._blocks(tmp_path / "result"))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="this system has no named pipes in folders")
def test_a_pipe_does_not_stop_the_search_for_ever(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(KnowledgeError, match="KNOWLEDGE_REFERENCES_UNKNOWN"):
        places_in_files([tmp_path], WANTED)


def test_the_folder_that_the_owner_named_may_itself_be_a_link(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "result").write_text(EVIDENCE, encoding="utf-8")
    create_link_or_skip(tmp_path / "real", tmp_path / "jobs", directory=True)
    assert set(places_in_files([tmp_path / "jobs"], WANTED)) == {EVIDENCE}
