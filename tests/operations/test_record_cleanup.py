# SPDX-License-Identifier: AGPL-3.0-only
"""Deleting expired operational records of one kind: a preview, the typed name, and nothing else goes."""
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from pados.cli import records as command
from pados.cli.main import app
from pados.config import Settings, get_settings
from pados.lifecycle.retention import CATALOG, PurgeRule
from pados.operations import record_cleanup

OLD, NEW = timedelta(days=40), timedelta(days=1)


def _entry(age: timedelta) -> dict[str, str]:
    return {"link": "WAN", "from": "CONNECTED", "to": "OFFLINE", "at": (datetime.now(UTC) - age).isoformat()}


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    history = tmp_path / "connectivity-history.json"
    history.write_text(json.dumps({"kind": "CONNECTIVITY_HISTORY", "retention_class": "R1_OPERATIONAL", "entries": [_entry(OLD), _entry(OLD), _entry(NEW)]}), encoding="utf-8")
    link = tmp_path / "connectivity.json"
    link.write_text(json.dumps({"wan_probe": {"host": "1.1.1.1", "port": 443}, "history_path": str(history)}), encoding="utf-8")
    state = tmp_path / "nodes"
    (state / "probes").mkdir(parents=True)
    for name, age in (("old", OLD), ("new", NEW)):
        path = state / "probes" / f"{name}.json"
        path.write_text("{}", encoding="utf-8")
        when = (datetime.now(UTC) - age).timestamp()
        os.utime(path, (when, when))
    kept = state / "evidence.json"
    kept.write_text("{}", encoding="utf-8")
    os.utime(kept, (0, 0))
    nodes = tmp_path / "compute-nodes.json"
    nodes.write_text(json.dumps({"state_dir": str(state), "nodes": []}), encoding="utf-8")
    for name, value in (("PADOS_CONNECTIVITY_CONFIG", str(link)), ("PADOS_COMPUTE_NODES_CONFIG", str(nodes)), ("PADOS_HERDR_CONFIG", ""),
                        ("PADOS_HOME", str(tmp_path / "home")), ("PADOS_CONFIG_FILE", str(tmp_path / "pados.env")), ("PADOS_ARTIFACT_ROOT", str(tmp_path / "runtime" / "artifacts"))):
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


def _run(*words: str) -> str:
    return CliRunner().invoke(app, ["storage", *words]).output


def test_every_deletable_kind_is_named_with_a_reason(settings: Settings) -> None:
    rows = {row["kind"]: row for row in record_cleanup.records_view(settings)}
    assert set(rows) == {kind.value for kind, policy in CATALOG.items() if policy.purge_rule is PurgeRule.DELETE_RECORD}
    assert (rows["CONNECTIVITY_HISTORY"]["state"], rows["CONNECTIVITY_HISTORY"]["expired"]) == ("HERE", 2)
    assert rows["MACHINE_CONNECTION_HISTORY"]["expired"] == 1 and "HERDR_TELEMETRY: this part is not set up" in _run("records")
    assert rows["CAPABILITY_STAGE_EVIDENCE"]["state"] == "EVIDENCE_IS_KEPT"
    text = _run("records")
    assert "2 expired in" in text and "delete-records KIND" in text


def test_only_expired_records_go_and_only_after_the_typed_name(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    history = tmp_path / "connectivity-history.json"
    before = history.read_bytes()
    assert "A_PERSON_AT_A_TERMINAL_IS_REQUIRED" in _run("delete-records", "CONNECTIVITY_HISTORY")
    assert history.read_bytes() == before  # the preview changed nothing
    monkeypatch.setattr(command, "confirmed", lambda _prompt, expected: expected)
    assert "deleted 2" in _run("delete-records", "CONNECTIVITY_HISTORY")
    assert len(json.loads(history.read_text(encoding="utf-8"))["entries"]) == 1
    assert "RECORDS_NOTHING_EXPIRED" in _run("delete-records", "CONNECTIVITY_HISTORY")
    assert "deleted 1" in _run("delete-records", "MACHINE_CONNECTION_HISTORY")
    assert sorted(path.name for path in (tmp_path / "nodes").rglob("*.json")) == ["evidence.json", "new.json"]


def test_a_deletion_is_on_record_before_it_happens_and_with_its_result(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command, "confirmed", lambda _prompt, expected: expected)
    book = record_cleanup.deletions()
    assert tmp_path in book.path.parents and book.entries() == []
    assert str(book.path) in _run("delete-records", "CONNECTIVITY_HISTORY").replace("\n", "")
    found = book.entries()
    assert [(item["state"], item["kind"]) for item in found] == [("STARTED", "CONNECTIVITY_HISTORY"), ("COMPLETED", "CONNECTIVITY_HISTORY")]
    assert found[0]["expired"] == 2 and found[1]["removed"] == 2 and found[0]["deletion_id"] == found[1]["deletion_id"]


@pytest.mark.parametrize("damage", [lambda path: path.write_text(path.read_text(encoding="utf-8").replace('"removed": 2', '"removed": 1'), encoding="utf-8"),
                                    lambda path: (path.unlink(), path.mkdir())])
def test_without_a_sound_record_nothing_is_deleted(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: Any) -> None:
    monkeypatch.setattr(command, "confirmed", lambda _prompt, expected: expected)
    _run("delete-records", "CONNECTIVITY_HISTORY")
    damage(record_cleanup.deletions().path)
    assert "RECORDS_AUDIT_DAMAGED" in _run("delete-records", "MACHINE_CONNECTION_HISTORY")
    assert (tmp_path / "nodes" / "probes" / "old.json").exists()


@pytest.mark.parametrize("content", ['{"entries": [1, 2]}', '{"my": "notes"}', "not json", '[1]'])
def test_a_file_of_somebody_else_is_never_rewritten(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    monkeypatch.setattr(command, "confirmed", lambda _prompt, expected: expected)
    history = tmp_path / "connectivity-history.json"
    history.write_text(content, encoding="utf-8")
    assert "RECORDS_FILE_NOT_RECOGNIZED" in _run("records") and "RECORDS_FILE_NOT_RECOGNIZED" in _run("delete-records", "CONNECTIVITY_HISTORY")
    assert history.read_text(encoding="utf-8") == content


@pytest.mark.parametrize("kind", ["AUDIT_CHAIN", "CAPABILITY_STAGE_EVIDENCE", "PROJECT_EVIDENCE", "EXECUTION_RECEIPT_SUMMARY", "DECISION_IDENTITY",
                                  "OPERATIONAL_LOG", "nothing"])
def test_evidence_receipts_approvals_and_audit_are_refused(settings: Settings, kind: str) -> None:
    assert "RECORDS_KIND_NOT_DELETABLE_HERE" in _run("delete-records", kind)


def test_a_broken_configuration_is_said_and_deletes_nothing(settings: Settings, tmp_path: Path) -> None:
    (tmp_path / "connectivity.json").write_text("{", encoding="utf-8")
    assert "RECORDS_CONFIGURATION_INVALID" in _run("delete-records", "CONNECTIVITY_HISTORY")
