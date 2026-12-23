# SPDX-License-Identifier: AGPL-3.0-only
"""Storage per project against the real tables: documents, evidence by job, budgets, and evidence nobody claims."""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from pados.config import Settings
from pados.db import session_scope
from pados.install.backup_targets import query
from pados.lifecycle.storage_policy import StorageBudget
from pados.operations.storage_usage import project_usage

pytestmark = pytest.mark.skipif(not os.environ.get("PADOS_FC_MIGRATION_TEST_DATABASE"),
                                reason="set PADOS_FC_MIGRATION_TEST_DATABASE (a disposable loopback server)")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def settings(tmp_path: Path) -> Iterator[Settings]:
    name = f"su_{uuid4().hex[:8]}"
    found = Settings().model_copy(update={
        "db_name": name, "operational_database_name": name, "artifact_root": str(tmp_path / "artifacts"),
        "product_workspace_root": str(tmp_path / "work")})
    query(found, "postgres", f'CREATE DATABASE "{name}"')
    try:
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "20261223_0023"], cwd=ROOT, check=True,
                       capture_output=True, env={**os.environ, "PADOS_DB_NAME": name})
        yield found
    finally:
        query(found, "postgres", f'DROP DATABASE "{name}" WITH (FORCE)')


def _file(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_usage_counts_each_project_once_and_never_guesses(settings: Settings, tmp_path: Path) -> None:
    inside, outside = tmp_path / "work" / "one", tmp_path / "elsewhere"
    _file(inside / "a.md", 100)
    _file(outside / "private.md", 5000)
    one, two = (str(query(settings, settings.db_name, "INSERT INTO projects (name, root_path) VALUES "
                          f"('{name}', '{root.as_posix()}') RETURNING id")[0]) for name, root in (("one", inside), ("two", outside)))
    job, stranger = uuid4(), uuid4()
    query(settings, settings.db_name, "SET session_replication_role = replica",  # only the job matters, not its request
          "INSERT INTO worker_jobs (id, project_id, request_id, approval_id, worker_id, worker_type, status, capability_id, "
          "working_directory, isolation_type, timeout_seconds, routing_explanation, idempotency_key) VALUES "
          f"('{job}', '{one}', '{uuid4()}', '{uuid4()}', 'w', 'DETERMINISTIC_TOOL', 'SUCCEEDED', 'RUN_STATIC_ANALYSIS', '.', "
          "'READ_ONLY', 60, 'test', 'k')")
    _file(Path(settings.artifact_root) / "worker_jobs" / str(job) / "log.txt", 60)
    _file(Path(settings.artifact_root) / "worker_jobs" / str(stranger) / "log.txt", 7)
    with session_scope(settings) as session:
        usage = project_usage(session, settings, StorageBudget(project_budget_bytes={one: 150}))
    rows = {row["project_id"]: row for row in usage["projects"]}
    assert (rows[one]["document_bytes"], rows[one]["evidence_bytes"], rows[one]["state"]) == (100, 60, "OVER_BUDGET")
    assert rows[two]["document_bytes"] is None and rows[two]["state"] == "NO_BUDGET"  # not in the workspace: not read
    assert usage["evidence_without_known_job_bytes"] == 7 and usage["truncated"] is False
