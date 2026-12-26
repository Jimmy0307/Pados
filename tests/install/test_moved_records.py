# SPDX-License-Identifier: AGPL-3.0-only
"""No sealed record covers a column that is rewritten when data goes to another place (``backup_places.LOCATORS``)."""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from pados.install import backup_places
from pados.loop import amendments
from pados.memory import freshness
from pados.memory.freshness import SourceState

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"


def _texts() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(MIGRATIONS.glob("*.py")))


def test_no_trigger_and_no_computed_column_guards_a_table_whose_paths_move() -> None:
    text = _texts()
    assert len(re.findall(r"CREATE TRIGGER", text)) >= 5, "the search still finds triggers"
    listed = "\n".join(re.findall(r"(?:HISTORY_TABLES = |for table in )\((.*?)\)", text, re.DOTALL))
    assert "result_acceptance_candidates" in listed
    for table, _ in backup_places.LOCATORS:
        assert f'"{table}"' not in listed, table
        assert not re.search(rf"TRIGGER\s+\S+[^;]{{0,200}}?\bON\s+{table}\b", text), table
        made = re.search(rf"CREATE TABLE {table} \((.*?)\n\s*\)", text, re.DOTALL)
        assert made and "GENERATED ALWAYS" not in made.group(1), table


def test_the_receipt_of_a_finished_job_is_the_same_at_the_new_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before, now = tmp_path / "a" / "PADOS-Data", tmp_path / "b" / "PADOS-Data"
    output = before / "data" / "artifacts" / "job" / "stdout.txt"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"done")
    row: dict[str, Any] = {"artifact_type": "stdout", "path": str(output), "sha256": hashlib.sha256(b"done").hexdigest()}
    monkeypatch.setattr(amendments, "_artifact_rows", lambda *_: [row])
    session: Any = None
    sealed = amendments._receipt_artifacts(session, "job", artifact_root=before / "data" / "artifacts")
    shutil.move(before, now)
    row["path"] = backup_places.moved_folder(row["path"], str(before), now)
    assert amendments._receipt_artifacts(session, "job", artifact_root=now / "data" / "artifacts") == sealed
    assert sealed[0][0]["path"] == "job/stdout.txt", "below its store, so the place is no part of it"


def test_evidence_is_checked_against_its_content_at_the_new_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = tmp_path / "b" / "PADOS-Data"
    now.mkdir(parents=True)
    (now / "note.md").write_bytes(b"text")
    stored = {"canonical_root": str(now), "canonical_path": backup_places.moved_folder("C:\\a\\PADOS-Data\\note.md", "C:\\a\\PADOS-Data", now)}
    monkeypatch.setattr(freshness, "_value", lambda _session, sql, *_: stored["canonical_root" if "canonical_root" in sql else "canonical_path"])
    session: Any = None
    source = "artifact:00000000-0000-0000-0000-000000000001"
    for content, expected in ((b"text", SourceState.UNCHANGED), (b"other", SourceState.CHANGED)):
        assert freshness.check_source(session, project_id="p", source_uri=source, source_hash=hashlib.sha256(content).hexdigest()) is expected
