# SPDX-License-Identifier: AGPL-3.0-only
"""``pados init --create-databases`` on a real server: all three databases, and a project whose plans can run."""
from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from pados.config import Settings, lane_settings
from pados.control.project_setup import ensure_local_proof_scope
from pados.install import database
from pados.loop.scope_authority import read_current_scope_version

pytestmark = pytest.mark.skipif(not os.environ.get("PADOS_FC_MIGRATION_TEST_DATABASE"),
                                reason="set PADOS_FC_MIGRATION_TEST_DATABASE (a disposable loopback server)")


@pytest.fixture
def settings(tmp_path: Path) -> Iterator[Settings]:
    name = f"inst_{uuid4().hex[:8]}"
    chosen = Settings().model_copy(update={
        "db_name": name, "operational_database_name": name, "corpus_database_name": f"{name}_corpus",
        "product_database_name": f"{name}_proof", "product_object_root": str(tmp_path / "objects")})
    try:
        yield chosen
    finally:
        engine = create_engine(lane_settings(chosen, "postgres").database_url, isolation_level="AUTOCOMMIT")
        with engine.connect() as connection:
            for lane in database.managed_lanes(chosen):
                connection.execute(text(f'DROP DATABASE IF EXISTS "{lane.database}" WITH (FORCE)'))
        engine.dispose()


def test_a_new_installation_has_a_usable_proof_database(settings: Settings) -> None:
    assert database.check(settings)["status"] == "BLOCKED"
    assert len(database.create_missing_databases(settings)) == 3
    done = database.upgrade(settings)
    assert done["status"] == "CURRENT", done
    assert [item["lane"] for item in done["applied"]] == ["operational", "corpus", "proof"]
    assert database.upgrade(settings)["applied"] == []
    project = str(uuid4())
    assert ensure_local_proof_scope(settings, project) == read_current_scope_version(settings, project) is not None


def test_a_proof_database_that_stopped_half_way_is_finished(settings: Settings) -> None:
    database.create_missing_databases(settings)
    proof = database.managed_lanes(settings)[2]
    half = database.Lane("operational", proof.database, database.PROOF_MAIN_REVISIONS[0])
    assert database._upgrade_lane(half, database.app_root()).returncode == 0
    assert database.lane_status(settings, proof).state is database.LaneState.UPGRADE_AVAILABLE
    assert database.upgrade(settings)["status"] == "CURRENT"
