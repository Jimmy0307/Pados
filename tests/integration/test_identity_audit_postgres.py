# SPDX-License-Identifier: AGPL-3.0-only
"""The audit table: upgrade over existing rows, downgrade, append-only, delivery once, and a database that is away."""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, OperationalError

from pados.config import Settings
from pados.identity.audit import AuditEvent, EventType, IdentityAudit
from pados.identity.audit_store import audit_engine, deliver, list_events
from pados.install.backup_targets import query

pytestmark = pytest.mark.skipif(not os.environ.get("PADOS_FC_MIGRATION_TEST_DATABASE"),
                                reason="set PADOS_FC_MIGRATION_TEST_DATABASE (a disposable loopback server)")
ROOT = Path(__file__).resolve().parents[2]
HEAD = "20261223_0023"
PREVIOUS = str(ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_revision(HEAD).down_revision)


def _alembic(database: str, *arguments: str) -> None:
    subprocess.run([sys.executable, "-m", "alembic", *arguments], cwd=ROOT, check=True, capture_output=True,
                   env={**os.environ, "PADOS_DB_NAME": database})


@pytest.fixture(scope="module")
def settings() -> Iterator[Settings]:
    name = f"ia_{uuid4().hex[:8]}"
    found = Settings().model_copy(update={"operational_database_name": name})
    query(found, "postgres", f'CREATE DATABASE "{name}"')
    try:
        _alembic(name, "upgrade", PREVIOUS)
        query(found, name, "insert into projects (name, root_path) values ('kept', '/tmp/kept')")
        _alembic(name, "upgrade", HEAD)
        yield found
    finally:
        query(found, "postgres", f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    found = audit_engine(settings)
    yield found
    found.dispose()


def _granted(audit: IdentityAudit, count: int) -> None:
    for number in range(count):
        audit.granted(AuditEvent(EventType.DEVICE_PAIRED, device_id=f"dev_{number}"))


def test_events_arrive_once_and_can_be_filtered(engine: Engine, tmp_path: Path) -> None:
    audit = IdentityAudit(tmp_path / "identity")
    _granted(audit, 3)
    audit.refused(AuditEvent(EventType.SSO_SIGN_IN, reason="OIDC_TOKEN_INVALID", provider_id="google"))
    batch = audit.spool.batches()[0]
    copy = batch.read_bytes()
    assert deliver(audit, engine) == 4 and not batch.exists()
    batch.write_bytes(copy)  # the server stopped after the commit and before the file was removed
    deliver(audit, engine)
    events = list_events(engine)
    assert [event["subject_id"] for event in events] == [None, "dev_2", "dev_1", "dev_0"]
    assert [event["event_type"] for event in list_events(engine, outcome="REFUSED")] == ["SSO_SIGN_IN"]
    assert len(list_events(engine, event_type="DEVICE_PAIRED", limit=2)) == 2
    assert [event["subject_id"] for event in list_events(engine, before=events[1]["seq"])] == ["dev_1", "dev_0"]
    assert list_events(engine, subject="dev_1")[0]["surface"] == "LOCAL"


@pytest.mark.parametrize("statement", ["UPDATE identity_audit_events SET outcome = 'FAILED'",
                                       "DELETE FROM identity_audit_events", "TRUNCATE identity_audit_events"])
def test_recorded_events_cannot_be_changed(engine: Engine, tmp_path: Path, statement: str) -> None:
    audit = IdentityAudit(tmp_path / "identity")
    _granted(audit, 1)
    deliver(audit, engine)
    with pytest.raises(DBAPIError, match="IDENTITY_AUDIT_APPEND_ONLY"), engine.begin() as connection:
        connection.execute(text(statement))


def test_events_wait_while_the_database_is_away(settings: Settings, engine: Engine, tmp_path: Path) -> None:
    audit, away = IdentityAudit(tmp_path / "identity"), audit_engine(settings.model_copy(update={"db_port": 1}))
    _granted(audit, 1)
    for _ in range(2):
        with pytest.raises(OperationalError):
            deliver(audit, away)
        _granted(audit, 1)
    assert deliver(audit, engine) == 3 and audit.spool.batches() == []


def test_a_changed_batch_is_set_aside_and_the_others_pass(engine: Engine, tmp_path: Path) -> None:
    audit = IdentityAudit(tmp_path / "identity")
    _granted(audit, 1)
    changed = audit.spool.batches()[0]
    changed.write_bytes(changed.read_bytes().replace(b"DEVICE_PAIRED", b"not a type"))
    _granted(audit, 1)
    assert deliver(audit, engine) == 1
    assert [path.suffix for path in audit.spool.directory.iterdir() if path.name != ".lock"] == [".rejected"]


def test_downgrade_and_upgrade_keep_the_other_rows(settings: Settings) -> None:
    name = settings.operational_database_name
    _alembic(name, "downgrade", PREVIOUS)
    assert query(settings, name, "select to_regclass('identity_audit_events')") == [None]
    _alembic(name, "upgrade", HEAD)
    assert query(settings, name, "select name from projects") == ["kept"]
    assert query(settings, name, "select count(*) from identity_audit_events") == [0]
