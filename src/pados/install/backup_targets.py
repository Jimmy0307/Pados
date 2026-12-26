# SPDX-License-Identifier: AGPL-3.0-only
"""Where a restore writes: new databases and a new directory, taken away again when the restore does not finish.

Only what this run created is removed. While a restore runs its databases carry a comment, so that ``pados doctor``
can name the leftovers of one that was killed.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from pados.config import Settings, lane_settings
from pados.identity.private_folders import make_private_folder
from pados.install.backup_errors import BackupError
from pados.install.backup_process import Tools, disk_code, readable

UNFINISHED = "pados: restore not finished"
SCRIPT_PREFIX = "pados-restore-"
SCRIPT, _MARK = "restore.sql", "pados-restore.json"
_MARK_SCHEMA = "pados.install.restore-script.v1"
MAX_NAME = 63  # bytes that PostgreSQL keeps of a name
NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_SUFFIX = re.compile(r"^[a-z0-9_]{1,24}$")
_TRANSACTION_TIMEOUT_SINCE = 170000  # server_version_num of the first server that knows the parameter
_TRANSACTION_TIMEOUT = b"\nSET transaction_timeout = 0;"
_SCRIPT_HEADER_BYTES = 4096


@dataclass(frozen=True)
class Targets:
    databases: dict[str, str]  # lane -> new database
    directory: Path


def check_suffix(suffix: str) -> None:
    if not _SUFFIX.fullmatch(suffix):
        raise BackupError("RESTORE_SUFFIX_INVALID")


def restored_name(database: str, suffix: str) -> str:
    """``<database>_<suffix>``. A name that PostgreSQL would cut off is shortened and gets a mark of the whole name."""
    name = f"{database}_{suffix}"
    if len(name) <= MAX_NAME:
        return name
    ending = f"_{hashlib.sha256(database.encode()).hexdigest()[:8]}_{suffix}"
    return database[:MAX_NAME - len(ending)] + ending


def query(settings: Settings, database: str, *statements: str, otherwise: str = "DATABASE_NOT_READABLE") -> list[Any]:
    """The first column of the last statement. Statements run one by one, outside a transaction."""
    engine = create_engine(lane_settings(settings, database).database_url, isolation_level="AUTOCOMMIT",
                           connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            result = [connection.execute(text(item)) for item in statements][-1]
            return list(result.scalars()) if result.returns_rows else []
    except SQLAlchemyError:
        raise BackupError(otherwise) from None
    finally:
        engine.dispose()


def server_version(settings: Settings, database: str) -> int:
    return int(query(settings, database, "show server_version_num")[0])


@contextmanager
def new_targets(settings: Settings, client: Tools, manifest: dict[str, Any], *, suffix: str,
                files_to: Path, mark: str | None = None) -> Iterator[Targets]:
    """Create the targets; keep them only when the block succeeds. ``mark``: a comment of the caller's own, which stays."""
    check_suffix(suffix)
    directory = files_to.resolve()
    names = {str(item["lane"]): restored_name(str(item["database"]), suffix) for item in manifest["databases"]}
    if any(not NAME.fullmatch(name) for name in names.values()) or len(set(names.values())) != len(names):
        raise BackupError("RESTORE_DATABASE_NAME_INVALID")
    if directory.exists():
        raise BackupError("RESTORE_DIRECTORY_EXISTS")
    client.path("pg_restore")  # missing tools are reported before anything is created
    if server_version(settings, "postgres") < _TRANSACTION_TIMEOUT_SINCE:
        client.path("psql")
    if set(query(settings, "postgres", "select datname from pg_database")) & set(names.values()):
        raise BackupError("RESTORE_DATABASE_EXISTS")
    created: list[str] = []
    try:
        for name in names.values():
            # The name matches NAME: no quoting can be escaped.
            query(settings, "postgres", f'CREATE DATABASE "{name}" TEMPLATE template0',
                  otherwise="RESTORE_DATABASE_NOT_CREATED")
            created.append(name)
            set_comment(settings, name, mark or UNFINISHED)
        _new_directory(directory)
        try:
            yield Targets(names, directory)
            for name in created if mark is None else ():
                set_comment(settings, name, None)
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
    except BaseException:
        _drop(settings, created)
        raise


def set_comment(settings: Settings, database: str, comment: str | None) -> None:
    """The comment is one of the fixed texts of PADOS: nothing in it needs quoting."""
    said = "NULL" if comment is None else f"'{comment}'"
    query(settings, "postgres", f'COMMENT ON DATABASE "{database}" IS {said}', otherwise="RESTORE_DATABASE_NOT_CREATED")


def commented(settings: Settings, pattern: str) -> dict[str, str]:
    """The databases with a comment LIKE ``pattern``, by name."""
    rows = query(settings, "postgres", "SELECT datname || chr(10) || shobj_description(oid, 'pg_database') FROM pg_database "
                 f"WHERE shobj_description(oid, 'pg_database') LIKE '{pattern}'")
    return {name: comment for name, comment in (str(row).split("\n", 1) for row in rows)}


def _new_directory(directory: Path) -> None:
    try:
        make_private_folder(directory, parents=True)
    except FileExistsError:
        raise BackupError("RESTORE_DIRECTORY_EXISTS") from None
    except OSError as error:
        raise BackupError(disk_code(error, "RESTORE_NOT_WRITTEN")) from None


def drop(settings: Settings, name: str) -> None:
    """``FORCE`` ends the connections of a killed restore, but refuses while the server itself vacuums the database: our role may not
    end that. A plain ``DROP`` asks the vacuum to end and waits for it, so one of the three steps gets through."""
    for attempt, force in enumerate((" WITH (FORCE)", "", " WITH (FORCE)")):
        try:
            query(settings, "postgres", f'DROP DATABASE IF EXISTS "{name}"{force}')
            return
        except BackupError:
            if attempt == 2:
                raise


def _drop(settings: Settings, names: list[str]) -> None:
    for name in names:
        try:
            drop(settings, name)
        except BackupError:  # the first failure is the one to report; doctor finds the marked database
            continue


def mark_scratch(folder: Path) -> None:
    """Written before the script. Only a folder with this mark is ever cleaned up: anybody can make one with such a name."""
    (folder / _MARK).write_text(json.dumps({"schema": _MARK_SCHEMA, "folder": folder.name}), encoding="utf-8")


def is_own_scratch(folder: Path) -> bool:
    """A restore made this folder under this name; one that was renamed or copied is somebody's own."""
    try:
        mark = json.loads((folder / _MARK).read_text(encoding="utf-8"))
        return bool(mark["schema"] == _MARK_SCHEMA and mark["folder"] == folder.name)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def drop_mark(folder: Path) -> None:
    """The last step before an empty folder goes. A folder with anything else in it keeps its mark."""
    if [path.name for path in folder.iterdir()] == [_MARK] and is_own_scratch(folder):
        (folder / _MARK).unlink()


def load(client: Tools, settings: Settings, database: str, dump: Iterable[bytes]) -> None:
    """Load one dump. Client programs from 17 on always send ``SET transaction_timeout``, which an older server refuses.

    For such a server the dump becomes an SQL script, that one line becomes a comment, and psql runs the script in one
    transaction. The script is the only plaintext a restore writes besides its result: it lives in an owner-only
    directory and is removed whatever happens, except when the computer or the process is killed."""
    options = ["--no-owner", "--no-privileges"]
    if server_version(settings, database) >= _TRANSACTION_TIMEOUT_SINCE:
        client.feed(settings, "pg_restore", ["--dbname", database, *options, "--exit-on-error"], dump)
        return
    with tempfile.TemporaryDirectory(prefix=SCRIPT_PREFIX) as private:
        mark_scratch(Path(private))
        script = Path(private) / SCRIPT
        with script.open("xb"):  # it exists first, so that Windows can give its short name when the programs need that
            named = readable(script)
        client.feed(settings, "pg_restore", [*options, "--file", named], dump)
        with script.open("r+b") as file:
            header = file.read(_SCRIPT_HEADER_BYTES).partition(b"\nSELECT ")[0]  # the settings; no data comes before it
            position = header.find(_TRANSACTION_TIMEOUT)
            if position >= 0:
                file.seek(position + 1)
                file.write(b"--" + b" " * (len(_TRANSACTION_TIMEOUT) - 3))
        client.run(settings, "psql", ["--dbname", database, "--no-psqlrc", "--quiet", "--single-transaction",
                                      "--set", "ON_ERROR_STOP=1", "--file", named])
