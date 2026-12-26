# SPDX-License-Identifier: AGPL-3.0-only
"""A look into a database that came from another place, before its first normal start (``pados.install.carried_data``).

PostgreSQL runs alone for it (single-user mode): no port, no other session, no role or database settings, no event triggers. Every database
is asked whether it holds something that PADOS never makes and that runs with more rights than those of the role ``pados``. One find, and
the data is not used.

This reduces what a prepared database can do; it is no boundary. Who can write the files of a database can also change the tables in which
PostgreSQL itself keeps its functions, or damage a page so that PostgreSQL does something else, and then these questions are answered by the
prepared database. Functions of the role ``pados`` are allowed, because its own rights are all they have."""
from __future__ import annotations

import re

from pados.install.local_postgres import Cluster, PostgresError

_OURS = 16384  # PostgreSQL gives the numbers below to what it makes itself
_PADOS = "(SELECT oid FROM pg_authid WHERE rolname = 'pados'::name)"
# Asked first: with names of its own in pg_catalog, or changed tables there, no other answer would count.
_QUESTIONS = {
    "system tables": f"SELECT 1 FROM pg_proc WHERE oid >= {_OURS} AND pronamespace = 11 UNION ALL "
                     f"SELECT 1 FROM pg_operator WHERE oid >= {_OURS} AND oprnamespace = 11 UNION ALL "
                     f"SELECT 1 FROM pg_trigger WHERE tgrelid < {_OURS} UNION ALL "
                     f"SELECT 1 FROM pg_rewrite WHERE ev_class < {_OURS} AND oid >= {_OURS} UNION ALL "
                     f"SELECT 1 FROM pg_index WHERE indrelid < {_OURS} AND indexrelid >= {_OURS}",
    "roles": f"SELECT 1 FROM pg_authid WHERE (rolsuper AND oid <> 10) OR (oid >= {_OURS} AND (rolcreaterole OR rolreplication OR rolbypassrls)) "
             f"UNION ALL SELECT 1 FROM pg_auth_members WHERE member >= {_OURS} "
             f"UNION ALL SELECT 1 WHERE NOT EXISTS {_PADOS}",
    "settings of roles or databases": "SELECT 1 FROM pg_db_role_setting UNION ALL SELECT 1 FROM pg_parameter_acl",
    "names of databases": "SELECT 1 FROM pg_database WHERE datname::text !~ '^[a-z_][a-z0-9_]{0,62}$'::text",
    "extensions": "SELECT 1 FROM pg_extension WHERE extname <> ALL (ARRAY['plpgsql', 'vector', 'pgcrypto']::name[])",
    "languages": f"SELECT 1 FROM pg_language WHERE oid >= {_OURS}",
    # Functions of C and of PostgreSQL itself work with the memory of the server; only those of the two extensions are ours.
    "functions": f"SELECT 1 FROM pg_proc p WHERE p.oid >= {_OURS} AND p.prokind <> 'a'::\"char\" AND (p.prolang = 12 OR p.prolang = 13) AND NOT ("
                 "p.prolang = 13 AND p.probin = ANY (ARRAY['$libdir/vector', '$libdir/pgcrypto']::text[]) AND EXISTS (SELECT 1 FROM pg_depend d "
                 "WHERE d.classid = 1255 AND d.objid = p.oid AND d.refclassid = 3079 AND d.deptype = 'e'::\"char\"))",
    "functions with the rights of another role": f"SELECT 1 FROM pg_proc WHERE prosecdef AND proowner <> {_PADOS}",
    "rights on functions of PostgreSQL": "SELECT 1 FROM pg_proc p LEFT JOIN pg_init_privs i ON i.objoid = p.oid AND i.classoid = 1255 AND i.objsubid = 0 "
                                         f"WHERE p.oid < {_OURS} AND p.proacl IS DISTINCT FROM i.initprivs",
    "tables of another role": f"SELECT 1 FROM pg_class WHERE oid >= {_OURS} AND relnamespace <> 99 AND relowner <> {_PADOS}",
    "event triggers": "SELECT 1 FROM pg_event_trigger",
    "other servers": "SELECT 1 FROM pg_foreign_data_wrapper UNION ALL SELECT 1 FROM pg_subscription UNION ALL "
                     f"SELECT 1 FROM pg_tablespace WHERE oid >= {_OURS}",
}
_DONE = "every question was asked"
_ANSWER = re.compile(r'(?m)^\t 1: \S+ = "pados-check: ([^"]*)"\t')
_DATABASE = re.compile(r"database ([a-z_][a-z0-9_]{0,62})")
_NO_CONNECTION = -2  # a database whose deletion was interrupted: PostgreSQL opens it for nobody


def _statements() -> str:
    """One line each: PostgreSQL ends a statement at the end of the line here."""
    asked = [f"SELECT 'pados-check: {name}'::text WHERE EXISTS ({question});" for name, question in _QUESTIONS.items()]
    databases = f"SELECT 'pados-check: database '::text || datname::text FROM pg_database WHERE datconnlimit <> {_NO_CONNECTION};"
    return "\n".join(["SET search_path = pg_catalog;", *asked, databases, f"SELECT 'pados-check: {_DONE}'::text;"]) + "\n"


def _ask(cluster: Cluster, database: str) -> list[str]:
    log = cluster.home / "logs" / "postgres-setup.log"
    before = log.stat().st_size if log.is_file() else 0
    status = cluster.alone(database, _statements(), "-P", log=log)
    written = log.read_bytes()[before:].decode("utf-8", "replace")
    if "administrative permissions" in written:
        raise PostgresError("POSTGRES_NEEDS_NORMAL_RIGHTS")
    answers = _ANSWER.findall(written)
    if status != 0 or not answers or answers[-1] != _DONE:
        raise PostgresError("DATA_WITH_FOREIGN_CODE", f"{database}: not readable")
    return answers[:-1]


def look(cluster: Cluster) -> None:
    """The configuration was written by PADOS already, and nothing runs in the cluster."""
    waiting, seen = ["postgres"], set[str]()
    while waiting:
        database = waiting.pop()
        seen.add(database)
        answers = _ask(cluster, database)
        found = [answer for answer in answers if answer in _QUESTIONS]
        if found:
            raise PostgresError("DATA_WITH_FOREIGN_CODE", f"{database}: {', '.join(found)}")
        named = {match.group(1) for answer in answers if (match := _DATABASE.fullmatch(answer))}
        waiting += sorted(named - seen - set(waiting))


__all__ = ["look"]
