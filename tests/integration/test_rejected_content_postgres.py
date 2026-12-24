# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the fixture is imported by name and requested as a test parameter
"""Deleting the stored content of rejected results, with the real proof tables and a real object store."""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import typer
from typer.testing import CliRunner

from pados.cli import records as command
from pados.config import Settings, get_settings
from pados.lifecycle import purge
from pados.lifecycle.retention import DataKind
from pados.lifecycle.tombstones import TombstoneLedger
from pados.operations import record_cleanup, rejected_content
from pados.state_proof import StateProofService
from tests.integration.test_p6_19b_state_substrate import CountingProvider, _run, proof_service  # noqa: F401

KIND = DataKind.REJECTED_ARTIFACT_PAYLOAD
LATER = timedelta(days=40)


class Place:
    def __init__(self, proof: StateProofService, settings: Settings, ledger: Path) -> None:
        self.proof, self.settings, self.ledger, self.root = proof, settings, ledger, Path(settings.product_object_root)

    def result(self, answer: str | None = None, **more: Any) -> dict[str, Any]:
        return _run(self.proof, CountingProvider(answer), scope_id=f"scope-{uuid4()}", **more)["result"]

    def rejected(self) -> Path:
        """The file of an answer that is not in the agreed form."""
        return self.content(self.result(f"not the agreed form {uuid4()}"))

    def content(self, result: dict[str, Any]) -> Path:
        with self.proof.engine.connect() as connection:
            digest = connection.exec_driver_sql("SELECT o.content_hash FROM state_proof_results r JOIN state_proof_objects o "
                                                "ON o.id = r.output_object_id WHERE r.id = %(r)s", {"r": str(result["id"])}).scalar_one()
        return self.root / digest[:2] / digest[2:4] / digest

    def store(self, after: timedelta = LATER) -> record_cleanup.RecordStore:
        found = rejected_content.rejected_content(self.settings, datetime.now(UTC) + after)
        assert found is not None
        return found


@pytest.fixture
def place(proof_service: StateProofService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Place]:
    monkeypatch.setenv("PADOS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PADOS_CONFIG_FILE", str(tmp_path / "home" / "config" / "pados.env"))
    settings = get_settings().model_copy(update={
        "product_object_root": str(proof_service.object_store.root), "product_database_name": get_settings().db_name,
        "operational_database_name": "engine-another-database"})
    yield Place(proof_service, settings, tmp_path / "home" / "data" / "local" / rejected_content.FILE)


def _command(place: Place, store: record_cleanup.RecordStore, *words: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    app = typer.Typer()
    command.register_record_commands(app, {KIND: lambda _settings: store})
    monkeypatch.setattr(command, "get_settings", lambda: place.settings)
    return CliRunner().invoke(app, list(words))


def test_only_the_expired_content_of_rejected_results_goes_and_its_record_stays(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    rejected, second = place.rejected(), place.rejected()
    accepted = place.content(place.result())
    waiting = place.content(place.result(auto_commit=False))
    assert place.store(timedelta(days=1)).expired() == 0  # inside the window
    store = place.store()
    shown = _command(place, store, "records", monkeypatch=monkeypatch).output
    assert KIND.value in shown and "2 expired" in shown and rejected.exists() and not place.ledger.exists()

    asked: list[str] = []
    monkeypatch.setattr(command, "confirmed", lambda question, wanted: asked.append(wanted))
    done = _command(place, store, "delete-records", KIND.value, monkeypatch=monkeypatch)
    assert done.exit_code == 0 and "deleted 2" in done.output and asked == [KIND.value]
    assert not rejected.exists() and not second.exists() and accepted.exists() and waiting.exists()
    assert [item["state"] for item in record_cleanup.deletions().entries()] == ["STARTED", "COMPLETED"]
    tombstones = TombstoneLedger(place.ledger)
    assert tombstones.verify() and {item["record"]["artifact_hash"] for item in tombstones.entries()} == {rejected.name, second.name}
    with place.proof.engine.connect() as connection:
        kept = connection.exec_driver_sql("SELECT count(*) FROM state_proof_objects WHERE content_hash = %(h)s", {"h": rejected.name})
        assert kept.scalar_one() == 1
    assert place.store().expired() == 0


def test_without_the_typed_name_nothing_goes(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    rejected = place.rejected()
    done = _command(place, place.store(), "delete-records", KIND.value, monkeypatch=monkeypatch)  # no person at a terminal
    assert done.exit_code == 1 and rejected.exists() and not place.ledger.exists() and record_cleanup.deletions().entries() == []


def test_what_was_not_shown_or_was_accepted_meanwhile_stays(place: Place) -> None:
    text = f"the same answer {uuid4()}"
    changed, store = place.content(place.result(text)), place.store()
    assert store.expired() == 1
    new = place.rejected()
    place.result(text)  # a second result with the same content: the evidence is no longer the one that was shown
    assert record_cleanup.delete(store) == 0
    assert changed.exists() and new.exists()


def test_an_interrupted_deletion_is_counted_and_finished_by_the_next_one(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    rejected = place.rejected()

    class Stopped(RuntimeError):
        pass

    def stopping(real: Any) -> Any:
        def unlink(self: Any, name: str, identity: Any) -> bool:
            if name.endswith("purge-pending"):
                raise Stopped
            return bool(real(self, name, identity))

        return unlink

    with monkeypatch.context() as patch:
        for backend in purge.PinnedDir.__subclasses__():
            patch.setattr(backend, "unlink_verified", stopping(backend.unlink_verified))
        with pytest.raises(Stopped):
            record_cleanup.delete(place.store())
    assert [item["phase"] for item in TombstoneLedger(place.ledger).pending()] == ["PENDING"]
    left = list(rejected.parent.iterdir())
    assert len(left) == 1 and left[0].name.endswith("purge-pending")
    store = place.store()
    assert store.expired() == 1 and record_cleanup.delete(store) == 1
    assert list(rejected.parent.iterdir()) == [] and TombstoneLedger(place.ledger).pending() == []


def test_a_database_that_does_not_answer_is_said_and_a_missing_store_is_not_set_up(place: Place) -> None:
    away = place.settings.model_copy(update={"product_database_name": f"engine_missing_{uuid4().hex}"})
    store = rejected_content.rejected_content(away)
    assert store is not None
    with pytest.raises(record_cleanup.RecordsRefused, match="RECORDS_DATABASE_NOT_AVAILABLE"):
        store.expired()
    same = place.settings.model_copy(update={"operational_database_name": place.settings.product_database_name})
    with pytest.raises(record_cleanup.RecordsRefused, match="RECORDS_CONFIGURATION_INVALID"):
        rejected_content.rejected_content(same)
    for root in ("", str(place.root / "missing")):
        assert rejected_content.rejected_content(place.settings.model_copy(update={"product_object_root": root})) is None
