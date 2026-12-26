# SPDX-License-Identifier: AGPL-3.0-only
"""Database lanes for an installation: reachability, Alembic compatibility, and upgrades.

Targets come from Core ``Settings`` (``operational_revision`` / ``corpus_revision``) and upgrades run through the
existing ``alembic.ini`` / ``migrations/`` of the active runtime; nothing here defines a schema or a revision. The
proof lane holds the approved scope of each project; without it a plan can be neither submitted nor run. It has the two
fixed main revisions its own graph asks for, and then that graph (docs/product/QUICKSTART.md).
"""
from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from pados.config import PROOF_REVISION_HEAD, Settings, lane_settings
from pados.install import data_work

_DATABASE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
MAIN_GRAPH, PROOF_GRAPH = "alembic.ini", "alembic_p6_19b.ini"
PROOF_MAIN_REVISIONS = ("20260730_0011", "20260808_0013")  # EXPECTED_MAIN_ALEMBIC_HEADS of migrations/p6_19b/env.py


class LaneState(StrEnum):
    CURRENT = "CURRENT"
    UPGRADE_AVAILABLE = "UPGRADE_AVAILABLE"
    UNINITIALIZED = "UNINITIALIZED"
    INCOMPATIBLE = "INCOMPATIBLE"
    DATABASE_MISSING = "DATABASE_MISSING"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    UNREACHABLE = "UNREACHABLE"


@dataclass(frozen=True)
class Lane:
    name: str
    database: str
    target_revision: str

    @property
    def steps(self) -> tuple[tuple[str, str], ...]:
        """The Alembic graph and revision of each upgrade, in order."""
        if self.name != "proof":
            return ((MAIN_GRAPH, self.target_revision),)
        return (*((MAIN_GRAPH, revision) for revision in PROOF_MAIN_REVISIONS), (PROOF_GRAPH, self.target_revision))


@dataclass(frozen=True)
class LaneStatus:
    lane: str
    database: str
    target_revision: str
    state: LaneState
    revisions: tuple[str, ...] = ()
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["state"] = self.state.value
        payload["revisions"] = list(self.revisions)
        return payload


def app_root() -> Path:
    """The directory holding ``alembic.ini`` and ``migrations/`` next to the imported ``src/pados``."""
    import pados

    return Path(pados.__file__).resolve().parents[2]


def managed_lanes(settings: Settings) -> tuple[Lane, ...]:
    lanes = (
        Lane("operational", settings.operational_database_name, settings.operational_revision),
        Lane("corpus", settings.corpus_database_name, settings.corpus_revision),
    )
    if not settings.product_database_name:
        return lanes
    return (*lanes, Lane("proof", settings.product_database_name, PROOF_REVISION_HEAD))


def target_error(settings: Settings) -> str | None:
    names = [settings.db_name, settings.operational_database_name, settings.corpus_database_name]
    if settings.product_database_name:
        names.append(settings.product_database_name)
    if any(not _DATABASE_NAME.fullmatch(name) for name in names):
        return "DATABASE_NAME_INVALID"
    # Protected developer databases, lane separation and the active lane: the existing doctor rule.
    from pados.cli.main import _doctor_database_target_error

    return _doctor_database_target_error(settings)


def classify_connection_error(exc: BaseException) -> LaneState:
    original = getattr(exc, "orig", exc)
    sqlstate = str(getattr(original, "sqlstate", "") or "")
    message = str(original).casefold()
    if sqlstate == "3D000" or ("database" in message and "does not exist" in message):
        return LaneState.DATABASE_MISSING
    if sqlstate in {"28P01", "28000"} or "authentication failed" in message or "no password supplied" in message:
        return LaneState.AUTHENTICATION_FAILED
    return LaneState.UNREACHABLE


def ancestors_of(target: str, root: Path | None = None, graph: str = MAIN_GRAPH) -> frozenset[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    base = root or app_root()
    config = Config(str(base / graph))
    config.set_main_option("script_location", str(base / ("migrations/p6_19b" if graph == PROOF_GRAPH else "migrations")))
    script = ScriptDirectory.from_config(config)
    return frozenset(item.revision for item in script.iterate_revisions(target, "base"))


def _read_revisions(settings: Settings, table: str = "alembic_version") -> tuple[str, ...] | None:
    from pados.db import get_engine
    from pados.db.relations import relation_visible

    engine = get_engine(settings)
    try:
        with engine.connect() as connection:
            if not relation_visible(connection, table):
                return None
            rows = connection.execute(text(f"select version_num from {table}")).scalars().all()  # a constant name
            return tuple(sorted(str(row) for row in rows))
    finally:
        engine.dispose()


def _proof_status(lane: Lane, main: tuple[str, ...], proof: tuple[str, ...],
                  ancestors: Callable[[str], frozenset[str]]) -> LaneStatus:
    """The proof lane has two graphs; one that was started and not finished is continued, a foreign one is refused."""
    state, detail = LaneState.UPGRADE_AVAILABLE, ""
    if set(main) == set(PROOF_MAIN_REVISIONS) and proof == (lane.target_revision,):
        state = LaneState.CURRENT
    elif len(proof) > 1 or not set(proof) <= ancestors(lane.target_revision) | {lane.target_revision} or not all(
            item in PROOF_MAIN_REVISIONS or (not proof and item in _before_proof()) for item in main):
        state, detail = LaneState.INCOMPATIBLE, "not the revisions of a proof database of this runtime"
    return LaneStatus(lane.name, lane.database, lane.target_revision, state, (*main, *proof), detail)


def _before_proof() -> frozenset[str]:
    return frozenset().union(*(ancestors_of(item) for item in PROOF_MAIN_REVISIONS))


def _proof_ancestors(target: str) -> frozenset[str]:
    return ancestors_of(target, graph=PROOF_GRAPH)


def lane_status(settings: Settings, lane: Lane, ancestors: Callable[[str], frozenset[str]] = ancestors_of) -> LaneStatus:
    try:
        revisions = _read_revisions(lane_settings(settings, lane.database))
        proof = _read_revisions(lane_settings(settings, lane.database), "p6_19b_alembic_version") if lane.name == "proof" else None
    except (DBAPIError, SQLAlchemyError) as exc:
        return LaneStatus(lane.name, lane.database, lane.target_revision, classify_connection_error(exc),
                          detail=type(getattr(exc, "orig", exc)).__name__)
    if not revisions and proof:
        return LaneStatus(lane.name, lane.database, lane.target_revision, LaneState.INCOMPATIBLE, proof,
                          "a proof schema without the schema it is built on")
    if revisions is None or not revisions:
        return LaneStatus(lane.name, lane.database, lane.target_revision, LaneState.UNINITIALIZED)
    if lane.name == "proof":
        return _proof_status(lane, revisions, proof or (), _proof_ancestors)
    if settings.excluded_revision in revisions or len(revisions) != 1:
        return LaneStatus(lane.name, lane.database, lane.target_revision, LaneState.INCOMPATIBLE, revisions,
                          "revision set is not a single accepted head")
    (current,) = revisions
    if current == lane.target_revision:
        return LaneStatus(lane.name, lane.database, lane.target_revision, LaneState.CURRENT, revisions)
    if current in ancestors(lane.target_revision):
        return LaneStatus(lane.name, lane.database, lane.target_revision, LaneState.UPGRADE_AVAILABLE, revisions)
    return LaneStatus(lane.name, lane.database, lane.target_revision, LaneState.INCOMPATIBLE, revisions,
                      "database revision is not an ancestor of this runtime's target (newer or foreign schema)")


def driver_error() -> str | None:
    """psycopg needs a libpq: bundled (psycopg-binary) or the operating system's own (pure-Python mode)."""
    try:
        import psycopg  # noqa: F401
    except ImportError:
        return "DATABASE_DRIVER_UNAVAILABLE"
    return None


def check(settings: Settings, *, only: Collection[str] | None = None) -> dict[str, Any]:
    """``only``: the names of the lanes to look at; without it all of them."""
    error = driver_error() or target_error(settings)
    if error:
        return {"status": "BLOCKED", "error": error, "lanes": []}
    statuses = [lane_status(settings, lane) for lane in managed_lanes(settings) if only is None or lane.name in only]
    lanes = [item.as_dict() for item in statuses]
    missing = _vector_problem(settings, statuses)
    if missing:
        return {"status": "BLOCKED", "error": missing, "lanes": lanes}
    return {"status": _summary(statuses), "lanes": lanes}


def _vector_problem(settings: Settings, statuses: list[LaneStatus]) -> str | None:
    """Before a new database is filled: does this server have pgvector, and may this role add it? Without the check the
    migration would fail halfway with a message of the driver. An existing PADOS database has it already."""
    states = {item.state for item in statuses}
    empty = [item.database for item in statuses if item.state is LaneState.UNINITIALIZED]
    if states & {LaneState.UNREACHABLE, LaneState.AUTHENTICATION_FAILED} or not (empty or LaneState.DATABASE_MISSING in states):
        return None
    from pados.db import get_engine

    engine = get_engine(lane_settings(settings, empty[0] if empty else "postgres"))
    try:
        with engine.connect() as connection:
            row = connection.execute(text(
                "SELECT bool_or(installed), bool_or(trusted), (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) "
                "FROM pg_available_extension_versions WHERE name = 'vector'")).one()
    except (DBAPIError, SQLAlchemyError):
        return None  # the migration itself will say what is wrong
    finally:
        engine.dispose()
    if row[0] is None:
        return "PGVECTOR_MISSING"
    return None if row[0] or row[1] or row[2] or not empty else "PGVECTOR_NOT_ENABLED"


def _summary(statuses: list[LaneStatus]) -> str:
    states = {item.state for item in statuses}
    if states <= {LaneState.CURRENT}:
        return "CURRENT"
    if states & {LaneState.UNREACHABLE, LaneState.AUTHENTICATION_FAILED, LaneState.DATABASE_MISSING,
                 LaneState.INCOMPATIBLE}:
        return "BLOCKED"
    return "UPGRADE_REQUIRED"


def create_missing_databases(settings: Settings) -> list[str]:
    """Create managed lane databases that do not exist (explicit operator flag only)."""
    from sqlalchemy import create_engine

    error = target_error(settings)
    if error:
        raise ValueError(error)
    created: list[str] = []
    maintenance = lane_settings(settings, "postgres")
    engine = create_engine(maintenance.database_url, isolation_level="AUTOCOMMIT",
                           connect_args={"connect_timeout": 2})
    try:
        with engine.connect() as connection:
            for lane in managed_lanes(settings):
                exists = connection.execute(text("select 1 from pg_database where datname = :name"),
                                            {"name": lane.database}).scalar()
                if not exists:
                    connection.execute(text(f'CREATE DATABASE "{lane.database}"'))
                    created.append(lane.database)
    finally:
        engine.dispose()
    return created


def _upgrade_lane(lane: Lane, base: Path) -> subprocess.CompletedProcess[str]:
    """Every graph of the lane, in order; the first failure ends it."""
    for graph, revision in lane.steps:
        completed = data_work.migrate(base, graph, revision, lane.database)
        if completed.returncode != 0:
            break
    return completed


def upgrade(settings: Settings, *, root: Path | None = None, only: Collection[str] | None = None) -> dict[str, Any]:
    """Upgrade managed lanes that are UNINITIALIZED or UPGRADE_AVAILABLE to their exact target revision. ``only`` as in ``check``."""
    look = check if only is None else partial(check, only=only)
    before = look(settings)
    if before["status"] == "BLOCKED":
        return {"status": "BLOCKED", "before": before, "applied": []}
    base = root or app_root()
    applied: list[dict[str, Any]] = []
    states = {lane["lane"]: lane["state"] for lane in before["lanes"]}
    behind = {LaneState.UNINITIALIZED.value, LaneState.UPGRADE_AVAILABLE.value}
    for lane in managed_lanes(settings):
        if states.get(lane.name) not in behind:
            continue
        completed = _upgrade_lane(lane, base)
        applied.append({"lane": lane.name, "target_revision": lane.target_revision, "exit_code": completed.returncode})
        if completed.returncode != 0:
            # Report where every lane is now, so an operator can see which lanes moved before the failure (INST-4).
            return {"status": "FAILED", "before": before, "applied": applied,
                    "partial": any(item["exit_code"] == 0 for item in applied), "after": look(settings),
                    "detail": completed.stderr.strip().splitlines()[-1:] if completed.stderr else []}
    after = look(settings)
    return {"status": after["status"], "before": before, "applied": applied, "after": after}
