# SPDX-License-Identifier: AGPL-3.0-only
"""PostgreSQL integration gate for the RC2 invariants (D1 approval binding, D4 loop handoff, migrations).

Usage: postgres_integration_gate.py OUTDIR [--recreate] [--suite NAME ...]

Creates the disposable databases below on a LOOPBACK PostgreSQL named by ``PADOS_DB_HOST``/``PADOS_DB_PORT``/
``PADOS_DB_USER``/``PADOS_DB_PASSWORD``, migrates them with this checkout's Alembic scripts to the declared
heads, then runs each suite through ``regression_gate.py`` with skips refused (an integration test that skips
for lack of a database is a failure here, never a pass). Every database name is fixed and disposable; an
existing one is only dropped with ``--recreate``. The password is passed to child processes through the
environment and is never printed or written to the reports.

``OUTDIR/postgres-integration.json`` (schema ``pados.postgres-integration.v1``) is the runner record the
``postgres-integration`` runtime lane reads: the commit, the platform family, the finish time and, per suite, its
status and the SHA-256 of its ``postgres-<suite>.json`` report, so a suite report edited afterwards no longer matches.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from pados import config as pados_config  # noqa: E402

LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
OPS = "pados_ci_rc2_ops_test"          # D1 suite requires a *_test loopback database
D4 = "pados_rc2_d4_ci"                 # D4 suite requires a pados_rc2_d4_* loopback database
RESIDUAL = "pados_residual_plan_test"  # residual amendment suite requires exactly this name
PROOF = "pados_ci_rc2_proof"
MIGRATION = "pados_fc_migration_ci"   # migration suites require a pados_fc_migration_* database
DATABASES = (OPS, D4, RESIDUAL, PROOF, MIGRATION)
# Minimum passing tests per suite (the RC2 acceptance counts), so a silently shrunken suite fails the gate.
MIN_TESTS = {"d1-binding": 348, "d4-handoff": 254, "residual": 25, "proof-lane": 92, "p6-11": 7, "migration": 56}
# The pytest paths of each suite. The runtime lane registry repeats them (``suite_paths``) and the lane reader
# checks every suite report against them, so one suite's report cannot stand in for another's.
SUITE_PATHS: dict[str, tuple[str, ...]] = {
    # The approval-binding database also carries SEC-4 (approval lifecycle) and EXEC-1 (no-executor refusal).
    "d1-binding": ("tests/integration/test_rc2_approval_binding_postgres.py",
                   "tests/integration/test_sec4_approval_lifecycle_postgres.py",
                   "tests/integration/test_rc2_exec1_no_executor_route_postgres.py",
                   "tests/integration/test_op004_idempotency_postgres.py",
                   "tests/integration/test_control_work_request_capture_postgres.py",
                   "tests/integration/test_n1_schema_guard_postgres.py",
                   "tests/integration/test_work_management_postgres.py",
                   "tests/integration/test_replan_postgres.py",
                   "tests/integration/test_work_overviews_postgres.py",
                   "tests/integration/test_everyday_use_postgres.py",
                   "tests/integration/test_request_runs_postgres.py",
                   "tests/integration/test_chat_postgres.py",
                   "tests/integration/test_chat_pictures_postgres.py",
                   "tests/integration/test_memory_search_postgres.py",
                   "tests/integration/test_memory_desk_postgres.py",
                   "tests/integration/test_vault_postgres.py",
                   "tests/integration/test_chat_continuation_postgres.py",
                   "tests/integration/test_chat_cloud_postgres.py",
                   "tests/integration/test_workspace_planning_postgres.py",
                   "tests/integration/test_workspace_transfer_postgres.py",
                   "tests/integration/test_research_campaigns_postgres.py",
                   "tests/integration/test_task_suggestions_postgres.py",
                   "tests/integration/test_fitting_memories_postgres.py",
                   "tests/integration/test_work_memories_postgres.py",
                   "tests/integration/test_factory_project_level_postgres.py",
                   "tests/integration/test_remote_drafts_postgres.py"),
    # SEC-9 (model call outside the routing transaction) uses the D4 handoff database.
    "d4-handoff": ("tests/integration/test_rc2_loop_model_handoff_postgres.py",
                   "tests/integration/test_sec9_model_call_outside_transaction_postgres.py",
                   "tests/integration/test_op004_lease_model_takeover_postgres.py",
                   "tests/integration/test_loop_continuity_postgres.py",
                   "tests/integration/test_step_driver_postgres.py",
                   "tests/integration/test_corpus_ingest_postgres.py",
                   "tests/integration/test_project_knowledge_postgres.py",
                   "tests/integration/test_project_knowledge_isolation_postgres.py",
                   "tests/integration/test_device_live_postgres.py",
                   "tests/integration/test_device_permission_postgres.py",
                   "tests/integration/test_project_library_postgres.py",
                   "tests/integration/test_library_command_postgres.py",
                   "tests/integration/test_library_safety_postgres.py",
                   "tests/integration/test_library_read_again_postgres.py",
                   "tests/integration/test_schedules_postgres.py"),
    # The residual database also carries the OP-001 trace continuity suite (API -> TaskLoop -> job -> receipt).
    "residual": ("tests/integration/test_residual_plan_amendment_postgres.py",
                 "tests/integration/test_op001_trace_continuity_postgres.py",
                 "tests/integration/test_op004_lease_postgres.py",
                 "tests/integration/test_op004_create_idempotency_postgres.py",
                 "tests/integration/test_op004_db_deadline_postgres.py"),
    "proof-lane": ("tests/integration/test_final_convergence_product_loop_postgres.py",
                   "tests/integration/test_external_acceptance_webauthn_postgres.py",
                   "tests/integration/test_final_closure_approval_binding.py",
                   "tests/integration/test_remote_live_ports.py",
                   "tests/integration/test_accepted_result_memory_postgres.py",
                   "tests/integration/test_remote_live_tasks_postgres.py",
                   "tests/integration/test_remote_level_gate_postgres.py",
                   "tests/integration/test_remote_stop_postgres.py",
                   "tests/integration/test_local_result_acceptance_postgres.py",
                   "tests/integration/test_rejected_content_postgres.py"),
    "p6-11": ("tests/integration/test_p6_11_controller_postgres.py", "tests/integration/test_p6_11_gap_postgres.py",
              "tests/integration/test_p6_11_human_gate_postgres.py", "tests/integration/test_p6_11_outcome_postgres.py"),
    "migration": ("tests/integration/test_mcp_postgres.py",
                  "tests/integration/test_rc2_migration_0018.py",
                  "tests/integration/test_work_drafts_migration_0024.py",
                  "tests/integration/test_workspace_planning_migration_0025.py",
                  "tests/integration/test_work_inputs_migration_0026.py",
                  "tests/integration/test_schedules_migration_0027.py",
                  "tests/integration/test_chat_pictures_migration.py",
                  "tests/integration/test_final_convergence_migration_0017.py",
                  "tests/integration/test_backup_restore_postgres.py",
                  "tests/integration/test_chat_pictures_storage_postgres.py",
                  "tests/integration/test_knowledge_migration_0021.py",
                  "tests/integration/test_library_migration.py",
                  "tests/integration/test_identity_audit_postgres.py",
                  "tests/integration/test_storage_usage_postgres.py",
                  "tests/integration/test_runtime_plane_migration_0022.py",
                  "tests/integration/test_install_lanes_postgres.py"),
}


def _connection() -> dict[str, str]:
    values = {key: os.environ.get(f"PADOS_DB_{key.upper()}", "") for key in ("host", "port", "user", "password")}
    values["port"] = values["port"] or "5432"
    if values["host"] not in LOOPBACK or not values["user"] or not values["password"]:
        raise SystemExit("POSTGRES_GATE_REQUIRES_LOOPBACK_DATABASE_CREDENTIALS")
    return values


def _url(connection: dict[str, str], database: str) -> str:
    return (f"postgresql+psycopg://{quote(connection['user'])}:{quote(connection['password'])}"
            f"@{connection['host']}:{connection['port']}/{database}")


def _prepare(connection: dict[str, str], recreate: bool) -> None:
    import psycopg
    from psycopg.conninfo import make_conninfo

    def conninfo(database: str) -> str:
        return make_conninfo(dbname=database, **connection)  # host, port, user and the password

    with psycopg.connect(conninfo("postgres"), autocommit=True) as admin:
        for database in DATABASES:
            exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,)).fetchone()
            if exists and not recreate:
                raise SystemExit(f"POSTGRES_GATE_DATABASE_EXISTS {database} (pass --recreate to replace it)")
            admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
            admin.execute(f'CREATE DATABASE "{database}"')
    for database in DATABASES:
        with psycopg.connect(conninfo(database), autocommit=True) as target:
            target.execute("CREATE EXTENSION IF NOT EXISTS vector")


def _env(**extra: str) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    env.update(PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8", PADOS_ENV="test", **extra)
    return env


def _run(args: list[str], env: dict[str, str]) -> int:
    return subprocess.run([sys.executable, *args], cwd=ROOT, env=env, check=False).returncode


def _migrate(database: str, *targets: str, config: str = "alembic.ini") -> None:
    for target in targets:
        if _run(["-m", "alembic", "-c", config, "upgrade", target], _env(PADOS_DB_NAME=database)):
            raise SystemExit(f"POSTGRES_GATE_MIGRATION_FAILED {database} {target}")


def _summary(outdir: Path, results: dict[str, int]) -> dict[str, object]:
    def digest(name: str) -> str | None:
        report = outdir / f"postgres-{name}.json"
        return hashlib.sha256(report.read_bytes()).hexdigest() if report.is_file() else None

    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,  # noqa: S603,S607
                          check=False).stdout.strip()
    return {"schema_version": "pados.postgres-integration.v1",
            "status": "PASS" if not any(results.values()) else "FAIL",
            "suites": {name: ("PASS" if code == 0 else "FAIL") for name, code in results.items()},
            "suite_reports": {name: {"status": "PASS" if code == 0 else "FAIL", "sha256": digest(name)}
                              for name, code in results.items()},
            # platform.platform(): a WSL kernel string ("...-microsoft-standard-WSL2") is then visible to the reader.
            "source_commit": head, "platform": platform.platform(),
            "finished": datetime.now(UTC).isoformat()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("outdir", type=Path)
    parser.add_argument("--recreate", action="store_true")
    parser.add_argument("--suite", action="append", choices=sorted(MIN_TESTS))
    args = parser.parse_args(argv)
    connection = _connection()
    args.outdir.mkdir(parents=True, exist_ok=True)
    _prepare(connection, args.recreate)
    for database in (OPS, D4, RESIDUAL):
        _migrate(database, "heads")
    _migrate(PROOF, *pados_config.PROOF_FORMAL_MAIN_HEADS)
    _migrate(PROOF, "head", config="alembic_p6_19b.ini")
    proof_lane = {"PADOS_TEST_OPERATIONAL_DATABASE": OPS, "PADOS_DB_NAME": PROOF, "PADOS_PRODUCT_DATABASE_NAME": PROOF}
    ops_lane = {"PADOS_TEST_OPERATIONAL_DATABASE": OPS, "PADOS_DB_NAME": OPS, "PADOS_PRODUCT_DATABASE_NAME": PROOF}
    environments: dict[str, dict[str, str]] = {
        "d1-binding": {"PADOS_RC2_APPROVAL_BINDING_TEST_DATABASE_URL": _url(connection, OPS)},
        "d4-handoff": {"PADOS_RC2_D4_TEST_DATABASE_URL": _url(connection, D4)},
        "residual": {"PADOS_RESIDUAL_AMENDMENT_TEST_DATABASE_URL": _url(connection, RESIDUAL)},
        "proof-lane": proof_lane,
        "p6-11": ops_lane,
        "migration": {"PADOS_FC_MIGRATION_TEST_DATABASE": MIGRATION, "PADOS_DB_NAME": MIGRATION},
    }
    selected = args.suite or list(SUITE_PATHS)
    results: dict[str, int] = {}
    for name in selected:
        paths, extra = list(SUITE_PATHS[name]), environments[name]
        results[name] = _run([str(ROOT / "scripts/release/regression_gate.py"), f"postgres-{name}",
                              str(args.outdir / f"postgres-{name}.json"), "--no-skips",
                              "--min-tests", str(MIN_TESTS[name]), "--basetemp", str(args.outdir / f"pt-{name}"),
                              *paths], _env(**extra))
    summary = _summary(args.outdir, results)
    (args.outdir / "postgres-integration.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n",
                                                           encoding="utf-8")
    print(f"POSTGRES_INTEGRATION {summary['status']} {summary['suites']}")
    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
