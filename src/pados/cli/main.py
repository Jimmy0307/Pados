# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import Annotated, Any, NoReturn, cast
from uuid import UUID

import typer
from click import get_current_context
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from pados.config import (
    PROOF_REVISION_HEAD,
    Settings,
    artifact_root,
    get_settings,
    lane_revisions_accepted,
)
from pados.cli.ai_setup.cli import ai_app
from pados.db import check_database, get_engine, session_scope
from pados.db.relations import relation_visible
from pados.acceptance_keys.cli import key_app
from pados.remote.commands import remote_app
from pados.identity.cli import device_app
from pados.cli.abilities import abilities
from pados.cli.connectivity import connectivity_app
from pados.cli.knowledge import knowledge_app
from pados.cli.machine_access import register_access_commands, say_next, say_permission_left
from pados.cli.model import model_app
from pados.cli.model_measure import model_measure as _model_measure  # noqa: F401 - adds commands to model_app
from pados.cli.model_pull import model_pull as _model_pull  # noqa: F401 - adds a command to model_app
from pados.cli.node import node_app
from pados.cli.language_server import language_server_app
from pados.cli.project_check import check_app
from pados.cli.provider_key import provider_key_app
from pados.cli.records import register_record_commands
from pados.cli.work import goal_app, research_app, schedule_app
from pados.lifecycle.retention import DataKind
from pados.operations.record_cleanup import STORES, RecordStore
from pados.operations.rejected_content import rejected_content
from pados.cli.runtime import runtime_app
from pados.dev_factory.cli import factory_app
from pados.exclusive_inference.cli import exclusive_app
from pados.external_runtimes.cli import external_app
from pados.install.secrets_cli import secret_app
from pados.logging_config import configure_logging, get_logger, resolve_log_level
from pados.operability.context import bind_context, context_from_headers
from pados.operability.host_program import find_program, host_environment
from pados.loop import service as loop_service
from pados.loop.schemas import LoopCreate, TaskGoalCreate, TaskPlanCreate
from pados.memory import packet as context_packet
from pados.memory import service as memory_service
from pados.mcp_gateway.cli import register as register_mcp_gateway
from pados.mcp_server.cli import mcp_app
from pados.memory.retrieval import RetrievalRequest, search_memory
from pados.project_knowledge.indexing import installed_embedding
from pados.skills.cli import skill_app
from pados.step_driver.run_watch import cancel_run
from pados.worker import registry as worker_registry

app = typer.Typer(no_args_is_help=True)
project_app = typer.Typer(no_args_is_help=True)
memory_app = typer.Typer(no_args_is_help=True)
context_app = typer.Typer(no_args_is_help=True)
worker_app = typer.Typer(no_args_is_help=True)
loop_app = typer.Typer(no_args_is_help=True)
storage_app = typer.Typer(no_args_is_help=True, help="Storage report, cleanup and cold storage. Nothing is deleted without a confirmed preview.")
machine_app = typer.Typer(no_args_is_help=True, help="Machine connections (SSH key / ssh-agent / OS credential refs).")
app.add_typer(memory_app, name="memory")
app.add_typer(project_app, name="project")
project_app.add_typer(check_app, name="check")
app.add_typer(context_app, name="context")
app.add_typer(worker_app, name="worker")
app.add_typer(node_app, name="node")
app.add_typer(loop_app, name="loop")
app.add_typer(storage_app, name="storage")
app.add_typer(machine_app, name="machine")
app.add_typer(connectivity_app, name="connectivity")
app.add_typer(device_app, name="device")
app.add_typer(key_app, name="key")
app.add_typer(remote_app, name="remote")
app.add_typer(exclusive_app, name="exclusive")
app.add_typer(factory_app, name="factory")
app.add_typer(language_server_app, name="language-server")
app.add_typer(ai_app, name="ai")
app.add_typer(model_app, name="model")
app.add_typer(knowledge_app, name="knowledge")
app.add_typer(runtime_app, name="runtime")
app.add_typer(secret_app, name="secret")
app.add_typer(provider_key_app, name="provider-key")
register_mcp_gateway(mcp_app)
app.add_typer(mcp_app, name="mcp")
app.add_typer(skill_app, name="skill")
app.add_typer(external_app, name="external")
app.add_typer(goal_app, name="goal")
app.add_typer(schedule_app, name="schedule")
app.add_typer(research_app, name="research")
app.command("abilities")(abilities)

EVENT_TYPE_HELP = "Allowed values: " + ", ".join(sorted(memory_service.VALID_EVENT_PAYLOAD_KEYS))


def _debug_enabled() -> bool:
    context = get_current_context(silent=True)
    while context is not None:
        if bool(context.params.get("debug")):
            return True
        context = context.parent
    return False


def _operator_error(category: str, message: str) -> NoReturn:
    typer.echo(f"{category}: {message}", err=True)
    raise typer.Exit(code=2)


_INTEGRITY_FAILURE_CATEGORIES = {
    "23502": "not_null_violation",
    "23503": "foreign_key_violation",
    "23505": "unique_violation",
    "23514": "check_violation",
}


def _safe_identifier(value: object) -> str | None:
    candidate = str(value or "")
    if candidate and candidate.isascii() and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", candidate):
        return candidate
    return None


def _database_failure_details(exc: DBAPIError) -> dict[str, str]:
    original = getattr(exc, "orig", None)
    diagnostic = getattr(original, "diag", None)
    sqlstate = str(
        getattr(original, "sqlstate", None)
        or getattr(diagnostic, "sqlstate", None)
        or "unknown"
    )
    table_name = _safe_identifier(getattr(diagnostic, "table_name", None))
    column_name = _safe_identifier(getattr(diagnostic, "column_name", None))
    constraint_name = _safe_identifier(getattr(diagnostic, "constraint_name", None))
    if constraint_name is None and sqlstate == "23502" and table_name and column_name:
        constraint_name = f"{table_name}_{column_name}_not_null"
    if sqlstate in _INTEGRITY_FAILURE_CATEGORIES:
        failure_category = _INTEGRITY_FAILURE_CATEGORIES[sqlstate]
    elif sqlstate.startswith("23"):
        failure_category = "integrity_constraint_violation"
    else:
        failure_category = "database_error"
    return {
        "sqlstate": sqlstate,
        "constraint_name": constraint_name or "not_applicable",
        "column_name": column_name or "not_applicable",
        "failure_category": failure_category,
    }


def _record_database_failure(exc: DBAPIError) -> None:
    get_logger("pados.cli").error("database_operation_failed", **_database_failure_details(exc))


def operator_error_boundary[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    @wraps(func)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return func(*args, **kwargs)
        except typer.Exit:
            raise
        except (ValueError, TypeError, ValidationError, FileNotFoundError) as exc:
            if _debug_enabled():
                raise
            _operator_error("Validation error", str(exc))
        except PermissionError as exc:
            if _debug_enabled():
                raise
            _operator_error("Domain error", str(exc))
        except IntegrityError as exc:
            _record_database_failure(exc)
            if _debug_enabled():
                raise
            _operator_error("Database constraint error", "the requested operation was rejected")
        except DBAPIError as exc:
            _record_database_failure(exc)
            if _debug_enabled():
                raise
            _operator_error("Database error", "the database operation could not be completed")
        except Exception:
            if _debug_enabled():
                raise
            _operator_error("Unexpected internal error", "the command failed")
        raise AssertionError("operator error boundary did not terminate")

    return wrapped


def _assert_project_import_path() -> None:
    import pados

    actual = Path(pados.__file__).resolve()
    expected = (Path.cwd() / "src" / "pados" / "__init__.py").resolve()
    if actual != expected:
        # Said plainly: before this, a doctor run from another directory ended as "Unexpected internal error".
        _operator_error("WORKTREE_IMPORT_PATH_MISMATCH",
                        f"run this command from the PADOS checkout it is installed from ({actual.parents[2]}); "
                        f"the current directory is {Path.cwd()}")


@app.callback()
def main(
    context: typer.Context,
    debug: Annotated[bool, typer.Option("--debug", help="Show tracebacks for debugging.")] = False,
) -> None:
    """Personal Autonomous Development OS command line."""

    context.ensure_object(dict)
    context.obj["debug"] = debug
    # Log events go to standard error: standard output carries only a command's result (one JSON document with
    # --json), so it can be piped and parsed.
    try:
        level = get_settings().log_level
    except Exception:  # noqa: BLE001 - invalid settings are reported by the command itself (e.g. init, doctor)
        level = "INFO"
    configure_logging(level, to_stderr=True)
    # OP-001: one operation context per command, from PADOS_REQUEST_ID / PADOS_CORRELATION_ID when they are safe
    # identifiers, otherwise generated. It only traces (events, logs); it never authorizes or changes a command.
    operation = context_from_headers(os.environ.get("PADOS_REQUEST_ID"), os.environ.get("PADOS_CORRELATION_ID"),
                                     component="cli")
    context.obj["request_id"] = operation.request_id
    context.with_resource(bind_context(operation))


def _run(command: list[str]) -> tuple[int, str]:
    try:
        completed = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", check=False, timeout=10,
                                   env=host_environment(os.environ))
        output = (completed.stdout + completed.stderr).strip()
        return completed.returncode, output
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        output = (stdout + stderr).strip()
        return 124, output or "command timed out"


def _check_migrations(settings: Settings) -> dict[str, Any]:
    config_path = Path("alembic.ini")
    if not config_path.exists():
        return {"status": "error", "error": "alembic.ini not found"}

    def lane(lane_name: str, database: str, expected_revision: str) -> dict[str, Any]:
        lane_settings = settings.model_copy(update={"db_name": database})
        try:
            engine = get_engine(lane_settings)
            with engine.connect() as conn:
                rows: Any = conn.execute(text("select version_num from alembic_version")).scalars().all()
                proof_rows: Any = (
                    conn.execute(text(
                        "select version_num from p6_19b_alembic_version"
                        if relation_visible(conn, "p6_19b_alembic_version")
                        else "select null::text as version_num where false"
                    )).scalars().all()
                )
            revisions = sorted(str(row) for row in rows)
            proof_revisions = sorted(str(row) for row in proof_rows)
        except Exception as exc:  # noqa: BLE001 - doctor reports each lane failure as data
            return {
                "database": database,
                "current_revision": None,
                "expected_revision": expected_revision,
                "status": "error",
                "error": str(exc),
            }
        current_revision = revisions[0] if len(revisions) == 1 else None
        accepted = lane_revisions_accepted(settings, lane_name, revisions)
        if lane_name == "proof":
            accepted = accepted and proof_revisions == [PROOF_REVISION_HEAD]
        elif proof_revisions:
            # P6.15 separation: the proof graph never runs in operational or Corpus lanes.
            accepted = False
        result: dict[str, Any] = {
            "database": database,
            "current_revision": current_revision,
            "expected_revision": expected_revision,
            "status": "ok" if accepted else "error",
        }
        if len(revisions) != 1:
            result["current_revisions"] = revisions
        if lane_name == "proof" or proof_revisions:
            result["proof_revisions"] = proof_revisions
        if not accepted:
            result["error"] = f"{lane_name} lane revisions are not the exact expected set"
        return result

    lanes = {
        "operational": lane("operational", settings.operational_database_name, settings.operational_revision),
        "corpus": lane("corpus", settings.corpus_database_name, settings.corpus_revision),
    }
    if settings.product_database_name:
        lanes["proof"] = lane("proof", settings.product_database_name, PROOF_REVISION_HEAD)
    return {**lanes, "status": "ok" if all(item["status"] == "ok" for item in lanes.values()) else "error"}


def _doctor_database_target_error(settings: Settings) -> str | None:
    protected = {"pados_local_runtime", "pados_corpus_runtime", "pados_proof_runtime"}
    targets = {
        settings.db_name,
        settings.operational_database_name,
        settings.corpus_database_name,
        settings.product_database_name,
    }
    if targets & protected:
        return "PROTECTED_DATABASE_TARGET"
    lanes = [settings.operational_database_name, settings.corpus_database_name]
    if settings.product_database_name:
        lanes.append(settings.product_database_name)
    if len(set(lanes)) != len(lanes):
        return "DATABASE_LANES_MUST_DIFFER"
    if settings.db_name != settings.operational_database_name:
        return "ACTIVE_DATABASE_MUST_MATCH_OPERATIONAL_LANE"
    return None


def _system_health(settings: Settings) -> dict[str, Any]:
    from sqlalchemy.exc import SQLAlchemyError

    from pados.operations.service import system_health

    try:
        return system_health(settings)
    except SQLAlchemyError as exc:
        return {"ready": False, "error": type(exc).__name__}


def chat_provider_mode(settings: Settings) -> str:
    from pados.providers.factory import chat_provider_mode as mode

    return mode(settings)


@app.command()
def doctor(
    json_output: Annotated[bool, typer.Option("--json", help="Emit machine-readable JSON.")] = False,
) -> None:
    _assert_project_import_path()
    settings = get_settings()
    runtime_mode = settings.runtime_mode.lower()
    # The root callback already configured logging (and wrote any level problem once); doctor only reports it.
    log_level_problem = resolve_log_level(settings.log_level)[1]
    logger = get_logger("pados.cli")
    checks: dict[str, Any] = {
        "python": sys.version.split()[0],
        "runtime": {
            "mode": runtime_mode,
            "supported_modes": ["native", "wsl", "docker"],
        },
        "settings": {
            "env": settings.env,
            "runtime_mode": runtime_mode,
            "database_url": settings.safe_database_url,
            "chat_provider": settings.chat_provider,
            "chat_provider_mode": chat_provider_mode(settings),
            "embedding": installed_embedding(),
            "local_llm_concurrency": settings.local_llm_concurrency,
            # Reported, not fatal: an unknown level logs at INFO.
            "log_level": {"status": "invalid" if log_level_problem else "ok", "problem": log_level_problem},
        },
        "files": {
            "docker_compose": Path("docker-compose.yml").exists(),
            "alembic_ini": Path("alembic.ini").exists(),
            "migrations": Path("migrations").exists(),
        },
        "postgres_tools": {
            "psql": find_program("psql") is not None,
            "pg_dump": find_program("pg_dump") is not None,
            "pg_restore": find_program("pg_restore") is not None,
        },
    }

    docker = find_program("docker")
    checks["docker"] = {"required": runtime_mode == "docker", "available": docker is not None}
    if runtime_mode == "docker" and docker:
        code, output = _run([docker, "--context", "default", "compose", "version"])
        checks["docker"]["compose_exit_code"] = code
        checks["docker"]["compose"] = output

    target_error = _doctor_database_target_error(settings)
    if target_error:
        checks["database"] = {"status": "error", "error": target_error}
        checks["migrations"] = {"status": "error", "error": target_error}
    else:
        try:
            operational_settings = settings.model_copy(
                update={"db_name": settings.operational_database_name}
            )
            checks["database"] = check_database(operational_settings)
        except Exception as exc:  # noqa: BLE001 - doctor reports database failure as data
            checks["database"] = {"status": "error", "error": str(exc)}
        checks["migrations"] = _check_migrations(settings)
        checks["system_health"] = _system_health(operational_settings)

    supported_runtime = runtime_mode in checks["runtime"]["supported_modes"]
    docker_ok = runtime_mode != "docker" or (
        checks["files"]["docker_compose"] and checks["docker"]["available"]
    )
    pgvector_ok = checks["database"].get("pgvector") == "true"
    ok = (
        supported_runtime
        and checks["files"]["alembic_ini"]
        and checks["files"]["migrations"]
        and docker_ok
        and checks["database"].get("status") == "ok"
        and pgvector_ok
        and checks["migrations"].get("status") == "ok"
    )
    checks["status"] = "ok" if ok else "error"
    if not supported_runtime:
        checks["runtime"]["status"] = "unsupported"
    else:
        checks["runtime"]["status"] = "ok"

    from pados.execution.readiness import readiness

    checks["readiness"] = readiness(checks)
    from pados.enterprise.status import enterprise_status

    # Optional extension section: reported separately, never part of ``ok``.
    checks["enterprise"] = enterprise_status(settings.enterprise_config,
                                             core_ready=checks["readiness"]["ready"] is True)
    from pados.security_posture import security_posture

    checks["security_posture"] = security_posture(settings)
    from pados.compute_node.status import compute_nodes_status

    # Optional compute-node section: reported separately, never part of ``ok``.
    checks["compute_nodes"] = compute_nodes_status(settings.compute_nodes_config,
                                                   core_ready=checks["readiness"]["ready"] is True)
    from pados.connectivity.config import connectivity_status

    # Optional connectivity section: transport only, never part of ``ok``.
    checks["connectivity"] = connectivity_status(settings.connectivity_config,
                                                 core_ready=checks["readiness"]["ready"] is True,
                                                 compute_nodes=checks["compute_nodes"])
    from pados.herdr.visibility import herdr_visibility

    # Optional Herdr telemetry section: read-only, never part of ``ok`` (HERDR WORKING != PADOS ACCEPTED).
    checks["herdr"] = herdr_visibility(settings.herdr_config)
    from pados.machines.visibility import machine_visibility

    # Optional machine inventory section: references and connection states only, never part of ``ok``.
    checks["machines"] = machine_visibility(settings.machines_config)
    if json_output:
        typer.echo(json.dumps(checks, indent=2, sort_keys=True))
    else:
        typer.echo(f"pados doctor status={checks['status']}")
        typer.echo(f"database={checks['database'].get('status')}")
        typer.echo(f"docker={checks['docker']['available']}")
        typer.echo(f"core={checks['enterprise']['core']} enterprise={checks['enterprise']['status']}")
        typer.echo(f"compute_nodes={checks['compute_nodes']['status']}")
        typer.echo(f"connectivity={checks['connectivity']['status']}")
    logger.info("doctor_completed", status=checks["status"])
    if not ok:
        raise typer.Exit(1)


@project_app.command("create")
def project_create(
    name: Annotated[str, typer.Option("--name", help="Project name.")],
    root_path: Annotated[Path, typer.Option("--root-path", help="Existing project directory.")],
    classification: Annotated[str, typer.Option("--classification")] = "internal",
    default_branch: Annotated[str, typer.Option("--default-branch")] = "main",
    json_output: Annotated[bool, typer.Option("--json", help="Emit machine-readable JSON.")] = False,
) -> None:
    with session_scope() as session:
        project_id = memory_service.bootstrap_project(
            session,
            name=name,
            root_path=root_path,
            classification=classification,
            default_branch=default_branch,
        )
    _ensure_local_proof_scope(project_id)
    payload = {
        "status": "ok",
        "project_id": project_id,
        "canonical_root": str(root_path.expanduser().resolve()),
        "classification": classification,
        "default_branch": default_branch,
    }
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else project_id)


def _ensure_local_proof_scope(project_id: str) -> int | None:
    """Create the initial ScopeVersion through StateProof for a local dogfood project.

    This is idempotent project setup, not semantic acceptance. The ResultCandidate path only reads this head;
    approval and CAS remain in their existing governed interfaces. The same function backs ``POST /control/projects``
    (pados.control.project_setup), so the CLI and the Control Center share one setup path.
    """
    from pados.control.project_setup import ensure_local_proof_scope

    return ensure_local_proof_scope(get_settings(), project_id)


@project_app.command("initialize-proof-scope")
def project_initialize_proof_scope(
    project_id: Annotated[UUID, typer.Option("--project-id", help="Existing PADOS project UUID.")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Idempotently initialize the local proof scope after an interrupted project setup."""
    with session_scope() as session:
        exists = session.execute(
            text("SELECT 1 FROM projects WHERE id = CAST(:project_id AS uuid)"),
            {"project_id": str(project_id)},
        ).scalar_one_or_none()
    if exists is None:
        raise ValueError("PROJECT_NOT_FOUND")
    version = _ensure_local_proof_scope(str(project_id))
    if version is None:
        raise ValueError("LOCAL_PROOF_DATABASE_NOT_CONFIGURED")
    payload = {"status": "ok", "project_id": str(project_id), "scope_version": version}
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else f"scope:{version}")


@memory_app.command("project-register")
def memory_project_register(
    project_id: Annotated[UUID, typer.Option("--project-id", help="Existing project UUID.")],
    canonical_root: Annotated[Path, typer.Option("--canonical-root")],
    classification: Annotated[str, typer.Option("--classification")] = "internal",
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        memory_service.register_project(
            session,
            project_id=str(project_id),
            canonical_root=canonical_root,
            classification=classification,
        )
    payload = {"status": "ok", "project_id": str(project_id), "canonical_root": str(canonical_root.resolve())}
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else "project registered")


@memory_app.command("fact-add")
def memory_fact_add(
    project_id: Annotated[UUID, typer.Option("--project-id", help="Project UUID.")],
    title: Annotated[str, typer.Option("--title")],
    summary: Annotated[str, typer.Option("--summary")],
    source_uri: Annotated[str, typer.Option("--source-uri")],
    verification_status: Annotated[str, typer.Option("--verification-status")] = "UNVERIFIED",
    trust_level: Annotated[str, typer.Option("--trust-level")] = "OBSERVED",
    category: Annotated[str | None, typer.Option("--category", help="Structured category, e.g. failure.")] = None,
    origin_type: Annotated[str, typer.Option("--origin-type")] = "HUMAN",
    actor_type: Annotated[str | None, typer.Option("--actor-type")] = None,
    actor_id: Annotated[str | None, typer.Option("--actor-id")] = "cli-operator",
    run_id: Annotated[UUID | None, typer.Option("--run-id")] = None,
    result_ref: Annotated[str | None, typer.Option("--result-ref")] = None,
    evidence_ref: Annotated[str | None, typer.Option("--evidence-ref")] = None,
    evidence_status: Annotated[str, typer.Option("--evidence-status")] = "EVIDENCE_UNAVAILABLE",
    provider: Annotated[str | None, typer.Option("--provider")] = None,
    model: Annotated[str | None, typer.Option("--model")] = None,
    runtime: Annotated[str | None, typer.Option("--runtime")] = None,
    contract_id: Annotated[str | None, typer.Option("--contract-id")] = None,
    operation_key: Annotated[str | None, typer.Option("--operation-key")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        memory_id = memory_service.add_memory_record(
            session,
            project_id=str(project_id),
            memory_type="semantic",
            title=title,
            content_summary=summary,
            source_type=category or "observation",
            source_uri=source_uri,
            source_hash=None,
            source_trust_level=trust_level,
            verification_status=verification_status,
            freshness_status="CURRENT",
            importance=80,
            retrieval_priority=80,
            origin_type=origin_type,
            actor_type=actor_type or origin_type,
            actor_id=actor_id,
            run_id=str(run_id) if run_id is not None else None,
            result_ref=result_ref,
            evidence_ref=evidence_ref,
            evidence_status=evidence_status,
            provider=provider,
            model=model,
            runtime=runtime,
            contract_id=contract_id,
            operation_key=operation_key,
        )
    payload = {
        "status": "ok",
        "memory_id": memory_id,
        "authority_state": "CANDIDATE",
        "authority_version": 1,
        "context_eligible": False,
        "origin_type": origin_type,
    }
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else memory_id)


@memory_app.command("promote")
def memory_promote(
    memory_id: Annotated[UUID, typer.Option("--memory-id")],
    project_id: Annotated[UUID, typer.Option("--project-id")],
    expected_authority_version: Annotated[int, typer.Option("--expected-authority-version")],
    actor_type: Annotated[str, typer.Option("--actor-type")],
    actor_id: Annotated[str, typer.Option("--actor-id")],
    promotion_gate: Annotated[str, typer.Option("--promotion-gate")],
    authority_state: Annotated[str, typer.Option("--authority-state")] = "PROMOTED",
    evidence_ref: Annotated[str | None, typer.Option("--evidence-ref")] = None,
    evidence_status: Annotated[str, typer.Option("--evidence-status")] = "UNKNOWN",
    result_ref: Annotated[str | None, typer.Option("--result-ref")] = None,
    promotion_reason: Annotated[str | None, typer.Option("--promotion-reason")] = None,
    operation_key: Annotated[str | None, typer.Option("--operation-key")] = None,
    expected_superseded_version: Annotated[int | None, typer.Option("--expected-superseded-version")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        result = memory_service.promote_memory(
            session,
            memory_id=str(memory_id),
            project_id=str(project_id),
            expected_authority_version=expected_authority_version,
            authority_state=authority_state,
            actor_type=actor_type,
            actor_id=actor_id,
            promotion_gate=promotion_gate,
            evidence_ref=evidence_ref,
            evidence_status=evidence_status,
            result_ref=result_ref,
            promotion_reason=promotion_reason,
            operation_key=operation_key,
            expected_superseded_version=expected_superseded_version,
        )
    payload = {"status": "ok", "promotion": result}
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else str(result["memory_id"]))


@memory_app.command("decision-add")
def memory_decision_add(
    project_id: Annotated[UUID, typer.Option("--project-id", help="Project UUID.")],
    question: Annotated[str, typer.Option("--question")],
    decision: Annotated[str, typer.Option("--decision")],
    rationale: Annotated[str, typer.Option("--rationale")],
    status: Annotated[str, typer.Option("--status")] = "APPROVED",
    run_id: Annotated[UUID | None, typer.Option("--run-id", help="Optional run UUID.")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        decision_id = memory_service.record_decision(
            session,
            project_id=str(project_id),
            run_id=str(run_id) if run_id is not None else None,
            decision_type="architecture",
            question=question,
            decision=decision,
            rationale=rationale,
            status=status,
            decided_by="cli",
        )
    payload = {"status": "ok", "decision_id": decision_id}
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else decision_id)


@memory_app.command("decision-answer")
def memory_decision_answer(
    decision_id: Annotated[UUID, typer.Option("--decision-id", help="The proposed decision, from the decision queue.")],
    approve: Annotated[bool, typer.Option("--approve/--reject", help="The person's answer.")],
    rationale: Annotated[str, typer.Option("--rationale", help="Why. Kept with the decision.")],
) -> None:
    """Answer a proposed project decision. The answer is a new entry; the proposal is kept."""
    if not rationale.strip(" ."):
        raise typer.BadParameter("give the reason for the answer", param_hint="--rationale")
    if not (sys.stdin.isatty() and typer.confirm(f"{'Approve' if approve else 'Reject'} this decision as a person?")):
        typer.echo("DECISION_NEEDS_A_PERSON: run this in a terminal and confirm", err=True)
        raise typer.Exit(code=1)
    try:
        with session_scope() as session:
            answer = memory_service.answer_proposed_decision(session, str(decision_id), approve=approve,
                                                             rationale=rationale, decided_by="cli")
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from None
    typer.echo(answer)


@memory_app.command("artifact-register")
def memory_artifact_register(
    project_id: Annotated[UUID, typer.Option("--project-id", help="Project UUID.")],
    path: Annotated[Path, typer.Option("--path")],
    artifact_type: Annotated[str, typer.Option("--artifact-type")] = "report",
    run_id: Annotated[UUID | None, typer.Option("--run-id", help="Optional run UUID.")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        artifact_id = memory_service.register_artifact(
            session,
            project_id=str(project_id),
            path=path,
            artifact_type=artifact_type,
            run_id=str(run_id) if run_id is not None else None,
        )
    payload = {"status": "ok", "artifact_id": artifact_id}
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else artifact_id)


def _load_json_object(payload_json: str | None, payload_file: Path | None) -> dict[str, Any]:
    if payload_json is not None and payload_file is not None:
        raise ValueError("provide only one of --payload-json and --payload-file")
    if payload_file is not None:
        try:
            raw_payload = payload_file.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("payload file must be UTF-8 JSON") from exc
    else:
        raw_payload = payload_json if payload_json is not None else "{}"
    try:
        payload = json.loads(raw_payload)
    except json.JSONDecodeError as exc:
        raise ValueError("payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")  # noqa: TRY004 - CLI maps ValueError to a usage error
    return cast(dict[str, Any], payload)


@memory_app.command("event-add")
def memory_event_add(
    project_id: Annotated[UUID, typer.Option("--project-id", help="Project UUID.")],
    run_id: Annotated[UUID, typer.Option("--run-id", help="Run UUID.")],
    event_type: Annotated[str, typer.Option("--event-type", help=EVENT_TYPE_HELP)],
    payload_json: Annotated[str | None, typer.Option("--payload-json", help="Inline JSON object.")] = None,
    payload_file: Annotated[Path | None, typer.Option("--payload-file", help="UTF-8 JSON object file.")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    parsed_payload = _load_json_object(payload_json, payload_file)
    with session_scope() as session:
        event_id = memory_service.append_run_event(
            session,
            project_id=str(project_id),
            run_id=str(run_id),
            event_type=event_type,
            payload_json=parsed_payload,
        )
    result = {"status": "ok", "event_id": event_id}
    typer.echo(json.dumps(result, indent=2, sort_keys=True) if json_output else event_id)


@memory_app.command("search")
def memory_search(
    project_id: Annotated[UUID, typer.Option("--project-id", help="Project UUID.")],
    query: Annotated[str, typer.Option("--query")],
    max_tokens: Annotated[int, typer.Option("--max-tokens")] = 2000,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        rows = search_memory(
            session,
            RetrievalRequest(project_id=str(project_id), query=query, purpose="cli-search", max_tokens=max_tokens),
        )
    payload = {"status": "ok", "results": [row.__dict__ for row in rows]}
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else str(len(rows)))


@memory_app.command("stale")
def memory_stale(
    memory_id: Annotated[UUID, typer.Option("--memory-id", help="Memory UUID.")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        memory_service.mark_memory_stale(session, memory_id=str(memory_id))
    payload = {"status": "ok", "memory_id": str(memory_id), "freshness_status": "STALE"}
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else "stale")


@context_app.command("assemble")
def context_assemble(
    project_id: Annotated[UUID, typer.Option("--project-id", help="Project UUID.")],
    query: Annotated[str, typer.Option("--query")],
    purpose: Annotated[str, typer.Option("--purpose")],
    request_id: Annotated[str, typer.Option("--request-id")] = "cli",
    max_tokens: Annotated[int, typer.Option("--max-tokens")] = 2400,
    output_json: Annotated[Path | None, typer.Option("--output-json")] = None,
    output_markdown: Annotated[Path | None, typer.Option("--output-markdown")] = None,
) -> None:
    with session_scope() as session:
        packet_payload = context_packet.assemble_context_packet(
            session,
            request=RetrievalRequest(
                project_id=str(project_id),
                query=query,
                purpose=purpose,
                max_tokens=max_tokens,
            ),
            request_id=request_id,
        )
    if output_json and output_markdown:
        context_packet.write_packet_artifacts(
            packet_payload,
            json_path=output_json,
            markdown_path=output_markdown,
        )
    typer.echo(json.dumps(packet_payload, indent=2, sort_keys=True))


@context_app.command("inspect")
def context_inspect(
    packet_id: Annotated[UUID, typer.Option("--packet-id", help="Context packet UUID.")],
) -> None:
    with session_scope() as session:
        payload = context_packet.context_packet_json(session, str(packet_id))
    typer.echo(json.dumps(payload, indent=2, sort_keys=True))


@app.command()
def version(json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Show product, protocol, schema and migration versions."""
    from pados.versions import version_report

    report = version_report()
    typer.echo(json.dumps(report, indent=2, sort_keys=True) if json_output
               else f"pados {report['product']['version']} ({report['product']['channel']})")


@app.command()
def init(
    directory: Annotated[Path, typer.Option("--dir", help="Where to write .env and runtime/local.")] = Path("."),
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing .env.")] = False,
) -> None:
    """First-run setup: write a local .env with a unique control token (single-user, loopback)."""
    import hashlib
    import os
    import secrets as token_source

    root = directory.resolve()
    env_path = root / ".env"
    if env_path.exists() and not force:
        typer.echo(f"exists: {env_path} (use --force to overwrite)")
        raise typer.Exit(1)
    local = root / "runtime" / "local"
    for sub in ("workspace", "objects", "artifacts"):
        (local / sub).mkdir(parents=True, exist_ok=True)
    control_value = token_source.token_urlsafe(32)
    token_file = local / "control.token"
    if token_file.is_symlink() or env_path.is_symlink():
        raise typer.BadParameter("refusing to write the control token or .env through a symbolic link")
    # The token is a credential too: replaced, never written through an existing file (its mode or a hard link).
    _replace_private_text(token_file, control_value + "\n")
    lines = [
        "# Generated by `pados init` (LOCAL_SINGLE_USER profile). Edit the database password.",
        "PADOS_ENV=local", "PADOS_RUNTIME_MODE=native", "PADOS_API_HOST=127.0.0.1", "PADOS_API_PORT=8088",
        "PADOS_DB_HOST=127.0.0.1", "PADOS_DB_PORT=5432", "PADOS_DB_USER=pados",
        "PADOS_DB_PASSWORD=" + os.environ.get("PADOS_DB_PASSWORD", "CHANGE_ME"),
        # Dedicated dogfood lanes: the ``pados_*_runtime`` names are reserved for the protected canonical runtime
        # and `pados doctor` refuses them (PROTECTED_DATABASE_TARGET).
        "PADOS_DB_NAME=pados_dogfood_operational", "PADOS_OPERATIONAL_DATABASE_NAME=pados_dogfood_operational",
        "PADOS_PRODUCT_DATABASE_NAME=pados_dogfood_proof", "PADOS_CORPUS_DATABASE_NAME=pados_dogfood_corpus",
        "PADOS_PRODUCT_LOOP_ENABLED=false",
        f"PADOS_PRODUCT_WORKSPACE_ROOT={local / 'workspace'}", f"PADOS_PRODUCT_OBJECT_ROOT={local / 'objects'}",
        f"PADOS_ARTIFACT_ROOT={local / 'artifacts'}",
        "PADOS_PRODUCT_LOOP_PROVIDER=AUTO",
        "PADOS_CONTROL_API_TOKEN_HASH=" + hashlib.sha256(control_value.encode("utf-8")).hexdigest().upper(),
        # Unified Identity & Session (browser pairing): off until the operator enables it.
        f"PADOS_IDENTITY_STORE_DIR={local / 'identity'}", "PADOS_IDENTITY_SESSIONS_ENABLED=false",
        "# Optional extensions (unset = not configured; never affects Core readiness):",
        "# PADOS_ENTERPRISE_CONFIG=examples/config/enterprise-synthetic.json",
        "# PADOS_COMPUTE_NODES_CONFIG=examples/config/compute-nodes-loopback.json",
        "# PADOS_MODEL_CATALOG=<written by `pados model register`; it prints the lines to add here>",
        "# PADOS_LOCAL_INFERENCE_TIMEOUT_SECONDS=30",
    ]
    _replace_private_text(env_path, "\n".join(lines) + "\n")
    for private in (token_file, env_path):  # both hold credentials or their hashes; owner-only where the OS allows
        os.chmod(private, 0o600)
    typer.echo(json.dumps({"env": str(env_path), "control_token_file": str(token_file),
                           "next": ["pados doctor", "alembic upgrade (see docs/product/QUICKSTART.md)", "pados serve"]},
                          indent=2))


def _replace_private_text(path: Path, text: str) -> None:
    """Atomically replace ``path`` with ``text`` that is owner-only from its first byte.

    The content goes to a fresh sibling file (``mkstemp``: exclusive create, mode 0600), which then replaces
    ``path``. It is never written through an existing file, so neither its old mode nor a hard link to it can
    expose the credentials.
    """
    import tempfile

    fd, staged = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(staged, path)
    except BaseException:
        Path(staged).unlink(missing_ok=True)
        raise


@app.command()
def serve() -> None:
    """Run the PADOS API on the configured loopback address, and on [::1] as well, where browsers look for localhost."""
    from pados.control.security import assert_localhost_binding, assert_unique_control_token

    from pados.identity.http import assert_session_transport
    from pados.install.serve import run_on_loopback
    from pados.operability.log_settings import server_log

    settings = get_settings()
    assert_session_transport(settings)  # sessions off loopback need the __Host- Secure cookie (identity design §3.9)
    assert_localhost_binding(settings)
    assert_unique_control_token(settings)
    # With sessions the cookie variant follows the request scheme: X-Forwarded-* must never rewrite it. The access
    # log is then off because it prints raw query strings (an OIDC callback carries the code and state); the
    # app's own request log records the route template only.
    options: dict[str, bool] = ({"proxy_headers": False, "access_log": False}
                                if settings.identity_sessions_enabled else {})
    with server_log("api", settings):
        run_on_loopback("pados.api.app:app", settings.api_host, settings.api_port, log_level="info", **options)


@worker_app.command("list")
def worker_list(json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    workers = worker_registry.discover_workers(get_settings())
    payload = {"status": "ok", **worker_registry.worker_lists(workers)}
    if json_output:
        typer.echo(json.dumps(payload, indent=2, sort_keys=True))
        return
    typer.echo("\n".join(name for name, worker in workers.items() if worker.runs_work_requests))
    typer.echo("Claude Code and Codex take no work requests; the development factory runs them: pados factory --help")


@worker_app.command("health")
def worker_health(
    worker_id: Annotated[str | None, typer.Option("--worker-id")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    workers = worker_registry.discover_workers(get_settings())
    selected = workers if worker_id is None else {worker_id: workers[worker_id]}
    payload = {
        "status": "ok",
        "health": [worker_registry.worker_health_payload(worker) for worker in selected.values()],
    }
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else "\n".join(selected))


@worker_app.command("capabilities")
def worker_capabilities(json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    capabilities = worker_registry.capability_registry()
    payload = {"status": "ok", "capabilities": [item.model_dump(mode="json") for item in capabilities.values()]}
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else "\n".join(cap.value for cap in capabilities))


@worker_app.command("diagnose")
def worker_diagnose(json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    workers = worker_registry.discover_workers(get_settings())
    capabilities = worker_registry.capability_registry()
    payload = {
        "status": "ok",
        **worker_registry.worker_lists(workers),
        "capability_count": len(capabilities),
        "fail_closed": [
            worker.worker_id
            for worker in workers.values()
            if worker.availability.value in {"UNAVAILABLE", "AUTH_REQUIRED", "DISABLED"}
        ],
    }
    typer.echo(json.dumps(payload, indent=2, sort_keys=True) if json_output else "worker diagnose completed")


def _echo_json(payload: dict[str, Any] | list[dict[str, Any]], json_output: bool) -> None:
    typer.echo(json.dumps(payload, indent=2, sort_keys=True, default=str) if json_output else str(payload))


def _payload(path: Path) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


@loop_app.command("create-goal")
def loop_create_goal(
    payload_json: Annotated[Path, typer.Option("--payload-json")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        row = loop_service.create_task_goal(session, TaskGoalCreate(**_payload(payload_json)))
    _echo_json({"status": "ok", "task_goal": row}, json_output)


@loop_app.command("create-plan")
def loop_create_plan(
    payload_json: Annotated[Path, typer.Option("--payload-json")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        row = loop_service.create_task_plan(
            session, TaskPlanCreate(**_payload(payload_json)), settings=get_settings()
        )
    _echo_json({"status": "ok", "task_plan": row}, json_output)


@loop_app.command("create")
def loop_create(
    payload_json: Annotated[Path, typer.Option("--payload-json")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        row = loop_service.create_loop(session, LoopCreate(**_payload(payload_json)))
    _echo_json({"status": "ok", "loop": row}, json_output)


@loop_app.command("start")
def loop_start(
    loop_id: Annotated[UUID, typer.Option("--loop-id", help="Loop UUID.")],
    owner: Annotated[str, typer.Option("--owner")] = "pados-cli",
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        row = loop_service.start_loop(session, str(loop_id), owner_instance=owner)
    _echo_json({"status": "ok", "loop": row}, json_output)


@loop_app.command("step")
def loop_step(
    loop_id: Annotated[UUID, typer.Option("--loop-id", help="Loop UUID.")],
    idempotency_key: Annotated[str, typer.Option("--idempotency-key")],
    owner: Annotated[str | None, typer.Option(
        "--owner", help="Hold the loop's lease as this owner; refused while another owner holds it.")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    from pados.compute_node.targets import refresh_devices

    refresh_devices(get_settings())  # before any transaction: a slow device must not hold a lock
    # A local-model call runs after the routing transaction commits (RC2 SEC-9).
    result = loop_service.run_step(
        get_settings(),
        loop_id=str(loop_id),
        artifact_root=artifact_root(get_settings()),
        idempotency_key=idempotency_key,
        owner_instance=owner,
    )
    _echo_json({"status": "ok", **result}, json_output)


@loop_app.command("status")
def loop_status(
    loop_id: Annotated[UUID | None, typer.Option("--loop-id", help="Optional loop UUID.")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        payload: dict[str, Any] | list[dict[str, Any]]
        payload = loop_service.get_loop(session, str(loop_id)) if loop_id else loop_service.list_loops(session)
    _echo_json({"status": "ok", "loops": payload}, json_output)


@loop_app.command("inspect")
def loop_inspect(
    loop_id: Annotated[UUID, typer.Option("--loop-id", help="Loop UUID.")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    with session_scope() as session:
        payload = {
            "loop": loop_service.get_loop(session, str(loop_id)),
            "iterations": loop_service.loop_iterations(session, str(loop_id)),
            "events": loop_service.loop_events(session, str(loop_id)),
        }
    _echo_json({"status": "ok", **payload}, json_output)


@loop_app.command("submit-result-candidate")
def loop_submit_result_candidate(
    loop_id: Annotated[UUID, typer.Option("--loop-id", help="Completed TaskLoop UUID.")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Verify a completed loop and submit its ResultCandidate for governed human review."""
    from pados.loop import acceptance as loop_acceptance
    from pados.loop import scope_authority

    settings = get_settings()
    with session_scope(settings) as session:
        loop = loop_service.get_loop(session, str(loop_id))
        current_scope_version = scope_authority.read_current_scope_version(settings, str(loop["project_id"]))
        row = loop_acceptance.submit_result_candidate(
            session, str(loop_id), current_scope_version=current_scope_version
        )
        candidate = loop_acceptance.submission_projection(row)
    _echo_json({"status": "ok", "candidate": candidate}, json_output)


@loop_app.command("pause")
def loop_pause(loop_id: Annotated[UUID, typer.Option("--loop-id", help="Loop UUID.")], json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    with session_scope() as session:
        row = loop_service.pause_loop(session, str(loop_id))
    _echo_json({"status": "ok", "loop": row}, json_output)


@loop_app.command("resume")
def loop_resume(loop_id: Annotated[UUID, typer.Option("--loop-id", help="Loop UUID.")], json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    with session_scope() as session:
        row = loop_service.resume_loop(session, str(loop_id))
    _echo_json({"status": "ok", "loop": row}, json_output)


@loop_app.command("cancel")
def loop_cancel(loop_id: Annotated[UUID, typer.Option("--loop-id", help="Loop UUID.")], json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    row = cancel_run(get_settings(), str(loop_id), session_factory=session_scope)
    _echo_json({"status": "ok", "loop": row}, json_output)


@loop_app.command("events")
def loop_events(loop_id: Annotated[UUID, typer.Option("--loop-id", help="Loop UUID.")], json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    with session_scope() as session:
        rows = loop_service.loop_events(session, str(loop_id))
    _echo_json({"status": "ok", "events": rows}, json_output)


@loop_app.command("diagnose")
def loop_diagnose(json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    payload = {
        "status": "ok",
        "bounded": True,
        "deterministic": True,
        "approval_aware": True,
        "fail_closed": True,
        "commands": [
            "create-goal",
            "create-plan",
            "create",
            "start",
            "status",
            "inspect",
            "pause",
            "resume",
            "cancel",
            "step",
            "events",
        ],
    }
    _echo_json(payload, json_output)


def _install_operator_error_boundaries() -> None:
    def install(group: typer.Typer) -> None:
        for command in group.registered_commands:
            if command.callback is not None:
                command.callback = operator_error_boundary(command.callback)
        for subgroup in group.registered_groups:
            if subgroup.typer_instance is not None:
                install(subgroup.typer_instance)

    install(app)


_install_operator_error_boundaries()


@storage_app.command("report")
def storage_report_command(
    runtime_root: Annotated[Path | None, typer.Option(
        "--runtime-root", help="Another runtime directory, with its own logs. Default: the one of the settings.")] = None,
    database: Annotated[bool, typer.Option("--database", help="Also account operational DB tables.")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Storage by category with an eligible_for_purge ESTIMATE. Never deletes anything."""
    from pados.config import lane_settings
    from pados.control.resource_summary import runtime_root as configured_root
    from pados.lifecycle.accounting import storage_report
    from pados.operability.log_settings import log_policy
    from pados.state_proof.service import build_proof_engine

    settings = get_settings()
    engine = None
    if database:
        engine = build_proof_engine(lane_settings(settings, settings.operational_database_name).database_url)
    herdr_root = None
    if settings.herdr_config:
        from pados.herdr.config import HerdrConfig, load_config

        loaded = load_config(settings.herdr_config)
        herdr_root = loaded.store_root if isinstance(loaded, HerdrConfig) else None
    log_root = log_policy(settings).directory if runtime_root is None else None
    report = storage_report(settings, runtime_root=(runtime_root or configured_root(settings)).resolve(), log_root=log_root, engine=engine, include_database=database,
                            herdr_root=herdr_root)
    if json_output:
        typer.echo(json.dumps(report, indent=2, sort_keys=True, default=str))
        return
    for name, category in sorted(report.get("categories", {}).items()):
        eligible = category.get("eligible_for_purge", {})
        typer.echo(f"{name} bytes={category.get('bytes', 0)} files={category.get('file_count', 0)} "
                   f"eligible_bytes={eligible.get('bytes', 0)}")
    typer.echo(f"recommendation_only={report.get('recommendation_only')} "
               f"autonomous_deletion={report.get('autonomous_deletion')}")


def _storage_refusal(error: Exception) -> typer.Exit:
    typer.echo(getattr(error, "code", "STORAGE_FAILED"), err=True)
    return typer.Exit(1)


@storage_app.command("cleanup")
def storage_cleanup_command(
    confirm: Annotated[str, typer.Option("--confirm", help="The plan hash of the preview.")] = "",
    at: Annotated[str, typer.Option("--at", help="The time of the preview.")] = "",
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Preview what can be deleted (old logs, cache, leftovers of a restore). Deletes only with --confirm and --at."""
    from pados.operations import storage_cleanup

    settings = get_settings()
    try:
        if confirm or at:
            typer.echo(json.dumps(storage_cleanup.apply(settings, plan_hash=confirm, generated_at=at), indent=2))
            return
        plan = storage_cleanup.preview(settings)
    except storage_cleanup.CleanupRefused as error:
        raise _storage_refusal(error) from None
    if json_output:
        typer.echo(json.dumps(plan, indent=2))
        return
    for row in plan["files"]:
        typer.echo(f"{row['class']} {row['name']} bytes={row['bytes']} age_days={row['age_seconds'] // 86400}")
    typer.echo(f"items={plan['items']} bytes={plan['bytes']} not_listed={plan['files_not_listed']}")
    if plan["items"]:
        typer.echo("Nothing was deleted. To delete exactly this, within 15 minutes:")
        typer.echo(f"pados storage cleanup --confirm {plan['plan_hash']} --at {plan['generated_at']}")


def _herdr_records(settings: Any) -> RecordStore | None:
    from pados.herdr.config import HerdrConfig

    if not settings.herdr_config:
        return None
    store = HerdrConfig.load(settings.herdr_config).store()
    return RecordStore(DataKind.HERDR_TELEMETRY, store.path, store.expired, store.prune, store.recognized)


register_record_commands(storage_app, {**STORES, DataKind.HERDR_TELEMETRY: _herdr_records, DataKind.REJECTED_ARTIFACT_PAYLOAD: rejected_content})


@storage_app.command("move-backup")
def storage_move_backup(
    name: Annotated[str, typer.Argument(help="Name of a backup in PADOS_BACKUP_ROOT.")],
    confirm: Annotated[str, typer.Option("--confirm", help="The plan hash of the preview.")] = "",
) -> None:
    """Preview the move of one backup to PADOS_COLD_STORAGE_ROOT. Copies, checks and moves only with --confirm."""
    from pados.install.backup_errors import KEY_MESSAGES, BackupError
    from pados.operations import backup_sets

    settings = get_settings()
    try:
        if confirm:
            typer.echo(json.dumps(backup_sets.apply_move(settings, name, plan_hash=confirm), indent=2))
            return
        plan = backup_sets.plan_move(settings, name)
    except BackupError as error:
        raise _storage_refusal(error) from None
    typer.echo(f"{plan['from']} -> {plan['to']} files={len(plan['files'])} bytes={plan['bytes']}")
    if plan["others_may_read"]:
        typer.echo(KEY_MESSAGES["COLD_STORAGE_OTHERS_MAY_READ"])
    typer.echo("Nothing was moved. To copy, check the copy and then delete the original:")
    typer.echo(f"pados storage move-backup \"{name}\" --confirm {plan['plan_hash']}")


def _machine_store() -> Any:
    from pados.install.home import MACHINES, installed_home, optional_file
    from pados.machines.inventory import InventoryStore

    configured = get_settings().machines_config
    if not configured and installed_home() is None:  # a server from the source would not find a place chosen here
        typer.echo("PADOS_MACHINES_CONFIG_REQUIRED\nPADOS runs from its source here. Set PADOS_MACHINES_CONFIG to a file of your choice for this "
                   "command and for the server. An installed PADOS needs no setting.", err=True)
        raise typer.Exit(2)
    return InventoryStore(configured or str(optional_file(MACHINES)))


def _machine_probe(store: Any, policy_path: str | None) -> Any:
    """OpenSshProbe with the operator credential policy (a separate owner-only file, never the inventory).

    Without a readable policy the probe still pins host keys but never resolves or uses a credential.
    """
    from pados.machines.errors import MachineError
    from pados.machines.policy import CredentialPolicy, default_policy_path
    from pados.machines.ssh import OpenSshProbe

    path = policy_path or default_policy_path(store.path)
    try:
        policy = CredentialPolicy.load(path, root=store.path.parent if policy_path is None else None)
    except MachineError as exc:  # codes only; the probe then reports CREDENTIAL_POLICY_REQUIRED
        typer.echo(exc.code, err=True)
        policy = None
    return OpenSshProbe(policy=policy)


def _machine_call(action: Callable[[], Any]) -> Any:
    from pados.machines.errors import MachineError

    try:
        return action()
    except MachineError as exc:  # codes only: never echoes hosts, usernames or references
        typer.echo(exc.code, err=True)
        raise typer.Exit(1) from None


@machine_app.command("list")
def machine_list(json_output: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Registered machines: identity, roles, connection state, staleness (no credentials)."""
    from pados.machines.ux import list_machines

    rows = _machine_call(lambda: list_machines(_machine_store()))
    if json_output:
        typer.echo(json.dumps(rows, indent=2, sort_keys=True, default=str))
        return
    if not rows:
        typer.echo("No machine is registered. This is optional: PADOS uses it to reach your other computers over SSH.\n"
                   "To register one: pados machine add --name NAME --host ADDRESS --user ACCOUNT")
    for row in rows:
        typer.echo(" ".join(f"{key}={row.get(key)}" for key in ("display_name", "machine_id", "connection_state")))


@machine_app.command("show")
def machine_show(name: Annotated[str, typer.Argument(help="Display name or machine id.")]) -> None:
    """Human summary of one machine (authentication shown as a reference scheme only)."""
    from pados.machines.ux import describe_machine

    # Same freshness projection as list / Mission Control: an old observation shows as STALE.
    typer.echo(_machine_call(lambda: describe_machine(_machine_store(), name)))


@machine_app.command("add")
def machine_add(
    name: Annotated[str, typer.Option("--name", help="Display name, e.g. Mac.")],
    host: Annotated[str, typer.Option("--host", help="Private/LAN/overlay IP or confirmed hostname.")],
    username: Annotated[str, typer.Option("--user", help="Account on the machine.")],
    auth: Annotated[str, typer.Option("--auth", help="ssh-agent | ssh-key | os-credential")] = "ssh-agent",
    auth_ref: Annotated[str | None, typer.Option("--auth-ref", help="secretref://, ssh-agent:// or oscred://")] = None,
    platform: Annotated[str, typer.Option("--platform", help="MACOS | LINUX | WINDOWS")] = "LINUX",
    role: Annotated[list[str] | None, typer.Option("--role", help="HOME_BASE, LOCAL_COMPUTE_NODE, ...")] = None,
    fingerprint: Annotated[str | None, typer.Option("--fingerprint", help="Expected SHA256:... host key.")] = None,
    accept_new_host_key: Annotated[bool, typer.Option("--accept-new-host-key")] = False,
    hostname_confirmed: Annotated[bool, typer.Option("--hostname-confirmed")] = False,
    port: Annotated[int, typer.Option("--port")] = 22,
    credential_policy: Annotated[str | None, typer.Option(
        "--credential-policy", help="Owner-only credential policy file (default: next to the inventory).")] = None,
) -> None:
    """Register a machine. Identity is its SSH host key; PADOS never stores a password."""
    from pados.machines.ux import add_machine, describe

    store = _machine_store()
    profile = _machine_call(lambda: add_machine(
        name, host, username, auth, store=store, probe=_machine_probe(store, credential_policy), port=port,
        platform=platform,
        roles=role or (), auth_ref=auth_ref, expected_fingerprint=fingerprint,
        accept_new_host_key=accept_new_host_key, hostname_confirmed=hostname_confirmed))
    typer.echo(describe(profile))
    say_next(store, profile.machine_id, policy_path=credential_policy)


@machine_app.command("test")
def machine_test(
    name: Annotated[str, typer.Argument(help="Display name or machine id.")],
    credential_policy: Annotated[str | None, typer.Option(
        "--credential-policy", help="Owner-only credential policy file (default: next to the inventory).")] = None,
) -> None:
    """Authentication-only test with the pinned host key (ssh -N: no session, no remote command, no password)."""
    from pados.machines.ux import check_machine

    store = _machine_store()
    result = _machine_call(lambda: check_machine(store, name, _machine_probe(store, credential_policy)))
    typer.echo(f"state={result.connection_state.value} code={result.code}")
    say_next(store, result.machine_id, result.code, credential_policy)


@machine_app.command("remove")
def machine_remove(name: Annotated[str, typer.Argument(help="Display name or machine id.")]) -> None:
    """Remove a machine from the inventory (its pinned host key is dropped with it)."""
    from pados.machines.ux import remove_machine

    store = _machine_store()
    machine_id = _machine_call(lambda: remove_machine(store, name))
    typer.echo(f"removed={machine_id}")
    say_permission_left(store, machine_id)


register_access_commands(machine_app, _machine_store)


if __name__ == "__main__":
    app()
