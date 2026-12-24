# SPDX-License-Identifier: AGPL-3.0-only
"""A result that is stored as a file keeps the document version it names."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from pados.project_knowledge import references
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.references import places_in_files, pair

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
