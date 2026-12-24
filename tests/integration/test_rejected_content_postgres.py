# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the fixture is imported by name and requested as a test parameter
"""Deleting the stored content of rejected results, with the real proof tables and a real object store."""
from __future__ import annotations

import threading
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
from pados.graph.cognition import CognitiveResponseError
from pados.lifecycle import purge
from pados.lifecycle.retention import DataKind
from pados.lifecycle.tombstones import TombstoneLedger
from pados.operations import record_cleanup, rejected_content
from pados.state_proof import StateProofService, repository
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
    monkeypatch.setattr(rejected_content, "_wait", lambda seconds: None)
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


class Writer:
    """A second result with the same answer whose process stands still between storing the bytes and its row in the database."""

    def __init__(self, place: Place, answer: str, monkeypatch: pytest.MonkeyPatch) -> None:
        self._place, self._answer, self._stored, self._go = place, answer, threading.Event(), threading.Event()
        self.result: dict[str, Any] = {}
        store, real = place.proof.object_store, place.proof.object_store.put_bytes

        def put_bytes(payload: bytes, **more: Any) -> Any:
            found = real(payload, **more)
            if threading.current_thread() is self._thread and more["object_kind"] == "RESULT_PAYLOAD":
                self._stored.set()
                assert self._go.wait(60)
            return found

        monkeypatch.setattr(store, "put_bytes", put_bytes, raising=False)
        self._thread = threading.Thread(target=self._write, daemon=True)

    def _write(self) -> None:
        self.result = self._place.result(self._answer, auto_commit=False)

    def store(self) -> None:
        self._thread.start()
        assert self._stored.wait(60)

    def commit(self) -> None:
        self._go.set()
        self._thread.join(60)
        assert self.result


def _same_answer_twice(place: Place, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Writer]:
    """The first run could not use the answer (it named evidence the run did not have); for the second run the same answer is right,
    so its result waits for a person."""
    answer = CountingProvider().response.replace("Proof output", f"Proof output {uuid4()}")
    with monkeypatch.context() as patch:
        patch.setattr("pados.state_proof.service.validate_evidence_refs", _not_this_one)
        rejected = place.result(answer)
    assert rejected["status"] == "INVALID_SCHEMA"
    return place.content(rejected), Writer(place, answer, monkeypatch)


def _not_this_one(*_given: Any) -> None:
    raise CognitiveResponseError("EVIDENCE_REFERENCE_UNKNOWN", "not this one")


def _phases(place: Place) -> list[str]:
    return [item["record"]["phase"] for item in TombstoneLedger(place.ledger).entries()]


def _names(folder: Path) -> list[str]:
    return [item.name for item in folder.iterdir()]


def test_a_waiting_result_that_used_the_old_file_gets_it_back(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    content, writer = _same_answer_twice(place, monkeypatch)
    before, store = content.read_bytes(), place.store()
    assert store.expired() == 1
    writer.store()  # it found the old file and wrote none of its own
    seen: list[bool] = []

    def during(seconds: float) -> None:
        assert seconds >= 5
        seen.append(content.exists())
        writer.commit()

    monkeypatch.setattr(rejected_content, "_wait", during)
    assert record_cleanup.delete(store) == 0
    assert seen == [False] and writer.result["status"] == "SUCCEEDED"
    assert content.read_bytes() == before and _names(content.parent) == [content.name]
    assert _phases(place) == ["PENDING", "ABORTED"] and place.store().expired() == 0


def test_a_waiting_result_that_is_written_after_the_deletion_has_its_own_file(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    content, writer = _same_answer_twice(place, monkeypatch)
    assert record_cleanup.delete(place.store()) == 1 and not content.exists()
    writer.store()
    writer.commit()
    assert content.exists() and place.store().expired() == 0


def test_a_file_that_a_writer_made_anew_meanwhile_is_never_touched(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    content, writer = _same_answer_twice(place, monkeypatch)
    made: list[int] = []

    def during(_seconds: float) -> None:
        writer.store()
        made.append(content.stat().st_mtime_ns)
        writer.commit()

    monkeypatch.setattr(rejected_content, "_wait", during)
    assert record_cleanup.delete(place.store()) == 0
    assert content.stat().st_mtime_ns == made[0] and _names(content.parent) == [content.name]


class Stopped(BaseException):
    """The process of the command ends here."""


def _stopping(*_given: Any) -> None:
    raise Stopped


@pytest.mark.parametrize("used", [True, False])
def test_a_command_that_ended_after_setting_the_file_aside_is_taken_back_or_finished(
        place: Place, monkeypatch: pytest.MonkeyPatch, used: bool) -> None:
    content, writer = _same_answer_twice(place, monkeypatch)
    if used:
        writer.store()
    with monkeypatch.context() as patch:
        patch.setattr(rejected_content, "_wait", _stopping)
        with pytest.raises(Stopped):
            record_cleanup.delete(place.store())
    assert not content.exists() and _phases(place) == ["PENDING"]
    if used:
        writer.commit()
    store = place.store()
    assert store.expired() == 1 and record_cleanup.delete(store) == (0 if used else 1)
    assert content.exists() is used and _names(content.parent) == ([content.name] if used else [])
    assert _phases(place) == ["PENDING", "ABORTED" if used else "COMPLETED"]


def test_a_command_that_ended_after_the_removal_only_lacks_its_record(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    content = place.rejected()
    real = TombstoneLedger.append

    def append(self: TombstoneLedger, record: Any) -> Any:
        if record["phase"] == "COMPLETED":
            raise Stopped
        return real(self, record)

    with monkeypatch.context() as patch:
        patch.setattr(TombstoneLedger, "append", append)
        with pytest.raises(Stopped):
            record_cleanup.delete(place.store())
    assert _names(content.parent) == [] and _phases(place) == ["PENDING"]
    assert record_cleanup.delete(place.store()) == 1 and _phases(place) == ["PENDING", "COMPLETED"]


@pytest.mark.parametrize("since", ["before", "meanwhile"])
def test_a_transaction_that_stays_open_loses_nothing(place: Place, monkeypatch: pytest.MonkeyPatch, since: str) -> None:
    content, _writer = _same_answer_twice(place, monkeypatch)
    monkeypatch.setattr(rejected_content, "_LOCK_MILLISECONDS", 200)
    store = place.store()
    with place.proof.engine.connect() as other:  # a writer that has begun and does not come to an end

        def begin(_seconds: float = 0) -> None:
            other.exec_driver_sql("INSERT INTO state_proof_objects (id, content_hash, size_bytes, media_type, storage_uri, object_kind) "
                                  "VALUES (%(i)s, %(h)s, 1, 'text/plain', 'x', 'OTHER')", {"i": str(uuid4()), "h": uuid4().hex * 2})

        if since == "before":
            begin()
        else:
            monkeypatch.setattr(rejected_content, "_wait", begin)
        with pytest.raises(record_cleanup.RecordsRefused, match="RECORDS_WORK_IS_RUNNING"):
            record_cleanup.delete(store)
        other.rollback()
    monkeypatch.setattr(rejected_content, "_wait", lambda seconds: None)
    assert content.exists() and _phases(place) == ([] if since == "before" else ["PENDING", "ABORTED"])
    assert [item["state"] for item in record_cleanup.deletions().entries()] == ["STARTED", "FAILED"]
    assert record_cleanup.delete(place.store()) == 1 and not content.exists()


def _open_run(place: Place) -> str:
    run = str(uuid4())
    ref = place.proof.object_store.put_json({"run": run}, object_kind="OTHER")
    with place.proof._session() as session:
        row = repository.register_object(session, ref)
        repository.register_product_read_index(session, run_id=run, scope_id="s", idempotency_key=run, context_object_id=str(row["id"]),
                                               context_hash=ref.content_hash)
        session.commit()
    return run


def _end_run(place: Place, run: str) -> None:
    ref = place.proof.object_store.put_json({"report": run}, object_kind="OTHER")
    with place.proof._session() as session:
        row = repository.register_object(session, ref)
        repository.update_product_read_index(session, run_id=run, final_report_object_id=str(row["id"]), final_report_hash=ref.content_hash)
        session.commit()


def test_nothing_is_touched_while_a_run_is_not_finished(place: Place) -> None:
    content, run = place.rejected(), _open_run(place)
    with pytest.raises(record_cleanup.RecordsRefused, match="RECORDS_WORK_IS_RUNNING"):
        record_cleanup.delete(place.store())
    assert content.exists() and not place.ledger.exists()
    _end_run(place, run)
    assert record_cleanup.delete(place.store()) == 1


def test_a_run_that_broke_off_a_day_ago_does_not_stop_the_deletion_forever(place: Place) -> None:
    content, run = place.rejected(), _open_run(place)
    with place.proof.engine.begin() as connection:
        connection.exec_driver_sql("UPDATE p6_21h_product_read_index SET updated_at = now() - interval '25 hours' WHERE run_id = %(r)s", {"r": run})
    assert record_cleanup.delete(place.store()) == 1 and not content.exists()


@pytest.mark.parametrize("event", ["run", "database", "interrupt"])
def test_what_was_set_aside_goes_back_when_the_command_can_not_be_sure(place: Place, monkeypatch: pytest.MonkeyPatch, event: str) -> None:
    content, store, runs = place.rejected(), place.store(), []
    assert store.expired() == 1

    def during(_seconds: float) -> None:
        if event == "run":
            runs.append(_open_run(place))
        elif event == "interrupt":
            raise KeyboardInterrupt
        else:
            monkeypatch.setattr(rejected_content, "_BARRIER", rejected_content.text("LOCK TABLE engine_no_such_table IN SHARE MODE"))

    monkeypatch.setattr(rejected_content, "_wait", during)
    expected: Any = KeyboardInterrupt if event == "interrupt" else record_cleanup.RecordsRefused
    with pytest.raises(expected):
        record_cleanup.delete(store)
    assert content.exists() and _phases(place) == ["PENDING", "ABORTED"]
    for run in runs:
        _end_run(place, run)


def test_leftovers_go_back_before_a_refusal(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    content = place.rejected()
    with monkeypatch.context() as patch:
        patch.setattr(rejected_content, "_wait", _stopping)
        with pytest.raises(Stopped):
            record_cleanup.delete(place.store())
    run = _open_run(place)
    with pytest.raises(record_cleanup.RecordsRefused, match="RECORDS_WORK_IS_RUNNING"):
        record_cleanup.delete(place.store())
    assert content.exists() and _phases(place) == ["PENDING", "ABORTED"]
    _end_run(place, run)
