# SPDX-License-Identifier: AGPL-3.0-only
"""``python -m pados.install postgres <action>``: what the ``pados`` command does with the private PostgreSQL."""
from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pados.connectivity.storage import StoreLockTimeout, store_lock
from pados.enterprise.key_store import DATABASE, InstallationSecrets, KeyStoreError
from pados.install import data_work, local_postgres, moved_home, postgres_users
from pados.install.backup_errors import BackupError
from pados.install.config_edit import update_config
from pados.install.envfile import is_managed, read_config
from pados.install.home import config_file, ensure_layout
from pados.install.local_postgres import Cluster, PostgresError

ACTIONS = ("create", "start", "stop", "status")
_WAIT_SECONDS = 180.0
_STOP_WAIT_SECONDS = 30.0  # for both locks together: a setup or a person waits for the answer
READY, GO = "READY", "go"
# What the owner reads. The code alone is enough for a program.
MESSAGES = {
    "POSTGRES_COMPONENT_MISSING": "This installation has no PostgreSQL of its own. Install PADOS again with the installer.",
    "POSTGRES_COMPONENT_INCOMPLETE": "Files of the PostgreSQL that came with PADOS are missing. Install PADOS again; your data stays.",
    "POSTGRES_COMPONENT_CHANGED": "Files of the PostgreSQL that came with PADOS were changed or damaged. Install PADOS again; "
                                  "your data stays.",
    "POSTGRES_OTHER_VERSION_PRESENT": "The database was made by another major version of PostgreSQL. Nothing was changed. Use the "
                                      "PADOS version that made it, make a backup there, and restore that one here.",
    "POSTGRES_DATA_MISSING": "The database folder of PADOS is missing. Nothing was created in its place. Restore a backup.",
    "POSTGRES_NEEDS_NORMAL_RIGHTS": "The password of the database must be renewed. Start PADOS once without administrator rights.",
    "POSTGRES_PATH_NOT_SUPPORTED": "The folder of PADOS has characters that PostgreSQL cannot read on this Windows. Choose "
                                   "another folder with PADOS_HOME.",
    "DATA_ON_NETWORK_FOLDER": "PADOS-Data lies in a network folder. Two computers could use the database at once and destroy it. "
                              "Put the folder of PADOS on a disk of this computer.",
    "DATA_DISK_WITHOUT_RIGHTS": "PADOS-Data lies on a disk without access rights (FAT or exFAT, as on many USB sticks). Other accounts "
                                "could read your data. Use a disk with NTFS.",
    "DATA_OF_ANOTHER_ACCOUNT": "PADOS-Data belongs to another account of Windows, for example one on another computer. Stop PADOS there, copy "
                               "(do not move) its folder to the disk, and copy it from the disk to a folder of this computer.",
    "DATA_FOLDER_NOT_WRITABLE": "PADOS cannot write into PADOS-Data. The disk is write-protected, or the folder belongs to another account. "
                                "Copy the folder of PADOS to a place where you may write.",
    "DATA_NOT_MOVED": "The folder of PADOS was carried to another place, and the databases could not be told. Start PADOS again.",
    "POSTGRES_NOT_STARTED": "The database did not start. See logs/postgres-setup.log and the folder log in the database folder.",
}
_WITH_DETAIL = frozenset({"POSTGRES_NOT_CREATED", "POSTGRES_NOT_STARTED"})
_OTHERWISE = "The database of PADOS could not be used. See logs/postgres-setup.log."


def message(error: PostgresError | KeyStoreError) -> str:
    """For the owner, with the last lines that PostgreSQL wrote. They say why, and hold no secret."""
    said = [line.strip() for line in str(getattr(error, "detail", "")).splitlines() if line.strip()]
    text = MESSAGES.get(error.code, _OTHERWISE)
    return f"{text} PostgreSQL said: {' / '.join(said[-3:])[-400:]}" if said and error.code in _WITH_DETAIL else text


def _create(home: Path) -> dict[str, Any]:
    """Make the cluster if there is none, start it, and return what the configuration needs."""
    ensure_layout(home)
    cluster = local_postgres.cluster(home)
    created = not cluster.exists
    if created:
        cluster.programs.verify()
        cluster.create(InstallationSecrets(home), local_postgres.free_port())
    port = _start_with_password(home, cluster, 0)
    return {"status": "RUNNING", "created": created, "port": port, "user": local_postgres.ROLE,
            "password_ref": local_postgres.PASSWORD_REF}


def _start_with_password(home: Path, cluster: Cluster, port: int) -> int:
    """Start it, and renew a password that is lost or that the server does not know (another computer or account)."""
    store = InstallationSecrets(home)
    used = cluster.start(port)
    password = store.get(DATABASE)
    if password and cluster.accepts(used, password):
        return used
    cluster.stop()
    cluster.reset_password(store)
    return cluster.start(used)


def _start(home: Path, values: dict[str, str]) -> dict[str, Any]:
    cluster = local_postgres.cluster(home)
    configured = values.get("PADOS_DB_PORT", "")
    was_running = cluster.process() is not None
    port = _start_with_password(home, cluster, int(configured) if configured.isdigit() else 0)
    if str(port) != configured:
        update_config(home, {"PADOS_DB_PORT": str(port)})
    moved_home.follow(home)
    return {"status": "RUNNING", "started": not was_running, "port": port}


def _stop(home: Path) -> dict[str, Any]:
    if postgres_users.living(home):
        return {"managed": True, "status": "IN_USE"}
    try:
        with data_work.changing(home):
            return {"managed": True, "status": "STOPPED" if local_postgres.cluster(home).stop() else "NOT_RUNNING"}
    except BackupError:
        return {"managed": True, "status": "IN_USE"}


def _is_managed_here(home: Path) -> bool:
    """Without a configuration that can be read, a server counts only when it runs from the data folder of this home: its own file there
    names the process and the time when it started."""
    with contextlib.suppress(OSError, ValueError):
        values = read_config(config_file(home))
        if any(name.startswith("PADOS_") for name in values):  # an empty file says as little as a missing one
            return is_managed(values)
    with contextlib.suppress(PostgresError):
        return local_postgres.cluster(home).process() is not None
    return False


def stop_when_told(home: Path, say: Callable[[str], None], told: Callable[[], str], ending: int | None = None) -> dict[str, Any]:
    """The stop of everything, in one piece. This takes what a refusal depends on before the caller ends the API: the lock of the database
    server and the lock of work on the data. It keeps both until the database is stopped, so that nothing can begin in between. Before
    ``READY`` nothing was changed. The API never takes one of the two, so its end does not wait for them.
    ``ending``: the process of the API. It has a mark as a user of the database, too, and is not another command."""
    deadline = time.monotonic() + _STOP_WAIT_SECONDS
    try:
        with store_lock(home / "state" / "postgres", timeout=_STOP_WAIT_SECONDS):
            managed = _is_managed_here(home)
            with data_work.changing(home, wait=max(0.0, deadline - time.monotonic())):
                if managed and set(postgres_users.living(home)) - {ending}:
                    return {"managed": True, "status": "IN_USE", "because": "ANOTHER_COMMAND"}
                say(READY)
                if told() != GO:  # the caller could not end the API, or it is gone
                    return {"managed": managed, "status": "NOT_STOPPED"}
                if not managed:
                    return {"managed": False, "status": "NOT_MANAGED"}
                return {"managed": True, "status": "STOPPED" if local_postgres.cluster(home).stop() else "NOT_RUNNING"}
    except BackupError:
        return {"managed": True, "status": "IN_USE", "because": "DATA_WORK"}
    except StoreLockTimeout:  # another command starts or stops the database server
        return {"managed": True, "status": "IN_USE", "because": "SERVER_BUSY"}


def run(action: str, home: Path, user: int | None = None) -> dict[str, Any]:
    """``user``: the process that needs the server from ``start`` until ``stop``. While another one does, it is not stopped."""
    if action == "stop":
        return _stop_now(home, user)
    if action in {"create", "start"}:
        moved_home.check_place(home)
    with store_lock(home / "state" / "postgres", timeout=_WAIT_SECONDS):
        if action == "create":
            return {"managed": True, **_create(home)}
        values = read_config(config_file(home))
        if not is_managed(values):
            return {"managed": False, "status": "NOT_MANAGED"}
        if action == "start":
            if user:
                postgres_users.add(home, user)
            return {"managed": True, **_start(home, values)}
        cluster = local_postgres.cluster(home)
        process = cluster.process()
        return {"managed": True, "status": "RUNNING" if process else "NOT_RUNNING", "port": process[1] if process else None,
                "version": cluster.programs.manifest()["postgresql"]["version"]}


def _stop_now(home: Path, user: int | None) -> dict[str, Any]:
    if user:
        postgres_users.remove(home, user)  # its own mark; nobody else touches it
    try:
        with store_lock(home / "state" / "postgres", timeout=_STOP_WAIT_SECONDS):
            if not _is_managed_here(home):
                return {"managed": False, "status": "NOT_MANAGED"}
            return _stop(home)
    except StoreLockTimeout:  # whoever starts it now uses it, and stops it afterwards
        return {"managed": True, "status": "IN_USE"}


__all__ = ["ACTIONS", "KeyStoreError", "PostgresError", "message", "run", "stop_when_told"]
