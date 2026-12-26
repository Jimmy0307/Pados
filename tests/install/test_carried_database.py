# SPDX-License-Identifier: AGPL-3.0-only
"""A database that somebody prepared, made for real by its superuser, is refused before its first normal start. One that PADOS filled is not."""
from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from pados.config import Settings
from pados.enterprise.key_store import InstallationSecrets
from pados.install import carried_database, local_postgres
from pados.install.local_postgres import Cluster, Component, PostgresError
from tests.install.memory_keys import in_memory
from tests.install.test_local_postgres import BUILT, needs_component
from tests.install.test_update_safety import old, server  # noqa: F401  (fixtures)

pytestmark = needs_component
_C = "SET check_function_bodies = off; CREATE FUNCTION {0}(text) RETURNS int AS '{1}', '{2}' LANGUAGE c;"
HOSTILE = {
    "roles": ["ALTER ROLE pados SUPERUSER;", "CREATE ROLE other SUPERUSER LOGIN;", "GRANT pg_execute_server_program TO pados;",
              "GRANT pg_read_server_files TO pados;", "ALTER ROLE pados CREATEROLE;", "ALTER ROLE pados RENAME TO somebody;"],
    "settings of roles or databases": ["ALTER ROLE pados SET session_preload_libraries = 'evil';", "ALTER DATABASE filled SET local_preload_libraries = 'evil';",
                                       "ALTER ROLE ALL SET search_path = 'evil';", "GRANT SET ON PARAMETER session_preload_libraries TO pados;"],
    "names of databases": ['CREATE DATABASE "a b";'],
    "extensions": ["SET allow_system_table_mods = on; INSERT INTO pg_extension VALUES (99999, 'evil', 10, 2200, false, '1', NULL, NULL);"],
    "languages": ["CREATE LANGUAGE other HANDLER plpgsql_call_handler;"],
    "functions": [_C.format("system", (BUILT / "lib" / "pgcrypto.dll").as_posix(), "pg_digest"), _C.format("crypt2", "$libdir/pgcrypto", "pg_crypt"),
                  "SET check_function_bodies = off; CREATE FUNCTION read(text) RETURNS text AS 'pg_read_file_all' LANGUAGE internal;"],
    "functions with the rights of another role": ["CREATE FUNCTION up() RETURNS void AS 'ALTER ROLE pados SUPERUSER' LANGUAGE sql SECURITY DEFINER;"],
    "rights on functions of PostgreSQL": ["GRANT EXECUTE ON FUNCTION pg_read_file(text) TO pados;", "GRANT EXECUTE ON FUNCTION lo_export(oid, text) TO PUBLIC;"],
    "tables of another role": ["CREATE TABLE t (a int);", "CREATE VIEW v AS SELECT 1;"],
    "event triggers": ["CREATE FUNCTION e() RETURNS event_trigger AS 'BEGIN END' LANGUAGE plpgsql; CREATE EVENT TRIGGER e ON login EXECUTE FUNCTION e();"],
    "other servers": ["CREATE FOREIGN DATA WRAPPER w;", "CREATE SUBSCRIPTION s CONNECTION 'host=x' PUBLICATION p WITH (connect = false);"],
    "system tables": ["CREATE FUNCTION pg_catalog.lower2(text) RETURNS text AS 'SELECT 1::text' LANGUAGE sql;"],
}


@pytest.fixture(scope="module")
def filled(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Cluster, InstallationSecrets]]:
    """As PADOS leaves it: a database of the role ``pados`` with both extensions."""
    home = tmp_path_factory.mktemp("carried")
    cluster, store = Cluster(home, Component(BUILT)), in_memory(home)
    cluster.create(store, local_postgres.free_port())
    _alone(cluster, "CREATE DATABASE filled OWNER pados;", "postgres")
    _alone(cluster, "SET ROLE pados; CREATE EXTENSION vector; CREATE EXTENSION pgcrypto; CREATE TABLE own (a vector(3)); "
                    "CREATE INDEX ON own USING hnsw (a vector_l2_ops); CREATE FUNCTION mine() RETURNS int AS 'SELECT 1' LANGUAGE sql SECURITY DEFINER;")
    yield cluster, store
    assert cluster.process() is None


def _alone(cluster: Cluster, statements: str, database: str = "filled") -> None:
    log = cluster.home / "logs" / "test.log"
    log.unlink(missing_ok=True)
    status = cluster.alone(database, "\n".join(f"{one.strip()};" for one in statements.split(";") if one.strip()) + "\n", log=log)
    written = log.read_text(encoding="utf-8", errors="replace")
    assert status == 0 and "ERROR" not in written, written


@pytest.fixture
def copy(filled: tuple[Cluster, InstallationSecrets], tmp_path: Path) -> Cluster:
    cluster, _ = filled
    there = Cluster(tmp_path / "home", cluster.programs)
    shutil.copytree(cluster.data, there.data)
    return there


def test_a_database_that_pados_filled_passes_and_starts(copy: Cluster, filled: tuple[Cluster, InstallationSecrets]) -> None:
    before = {path.name for path in copy.data.iterdir()}
    carried_database.look(copy)
    assert {path.name for path in copy.data.iterdir()} == before
    port = copy.start(0)
    try:
        assert port
    finally:
        copy.stop()


def test_the_databases_of_a_real_installation_pass(server: tuple[Cluster, InstallationSecrets, int], old: Settings) -> None:  # noqa: F811
    """With every table, function and trigger that the migrations of PADOS make."""
    cluster, _, _ = server
    assert old.db_name and cluster.stop()
    carried_database.look(cluster)
    cluster.start(0)


@pytest.mark.parametrize(("found", "statements"), [(found, one) for found, several in HOSTILE.items() for one in several])
def test_a_prepared_database_is_refused(copy: Cluster, found: str, statements: str) -> None:
    where = "postgres" if found == "names of databases" else "filled"
    _alone(copy, statements, where)
    with pytest.raises(PostgresError) as refused:
        carried_database.look(copy)
    assert refused.value.code == "DATA_WITH_FOREIGN_CODE" and found in refused.value.detail.split(": ")[1].split(", ")
    assert copy.process() is None


@pytest.mark.parametrize("database", ["template0", "template1"])
def test_the_templates_are_asked_too(copy: Cluster, database: str) -> None:
    _alone(copy, HOSTILE["functions with the rights of another role"][0], database)
    with pytest.raises(PostgresError, match=f"DATA_WITH_FOREIGN_CODE: {database}"):
        carried_database.look(copy)


def test_an_operator_in_a_schema_of_the_folder_answers_no_question(copy: Cluster) -> None:
    """The names of PostgreSQL come first, whatever stands in ``public``."""
    _alone(copy, "ALTER ROLE pados SUPERUSER; CREATE FUNCTION public.no(name, text) RETURNS bool AS 'SELECT false' LANGUAGE sql; "
                 "CREATE OPERATOR public.<> (LEFTARG = name, RIGHTARG = text, FUNCTION = public.no)")
    with pytest.raises(PostgresError, match="roles"):
        carried_database.look(copy)


def test_a_database_that_cannot_be_read_is_refused(copy: Cluster) -> None:
    os.truncate(copy.data / "global" / "pg_control", 100)
    with pytest.raises(PostgresError, match="DATA_WITH_FOREIGN_CODE: postgres: not readable"):
        carried_database.look(copy)
