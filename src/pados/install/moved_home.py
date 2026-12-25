# SPDX-License-Identifier: AGPL-3.0-only
"""The data of the portable ZIP can lie beside the program, in ``PADOS-Data``, and that folder is carried to other places.

PADOS stores some places in full: in its settings and in the databases (``backup_places.LOCATORS``). The mark of the data folder says
where the data was used last. When that is another place, everything that names it is changed before PADOS works with the data.
Each step can be repeated, and the mark is written last: a move that was interrupted is finished by the next start."""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pados.identity.private_folders import closed_folders, is_of_administrators, take_for_account
from pados.install import home_marker
from pados.install.backup_errors import BackupError
from pados.install.backup_places import moved_folder, rename_folder
from pados.install.config_edit import update_config, write_text
from pados.install.envfile import bootstrap, read_config
from pados.install.home import config_file
from pados.install.local_postgres import PostgresError

FOLDER = "PADOS-Data"
_KEYS = "keys-stayed-behind.json"
_FILES = ("remote.json", "activation.json")
_WORKSPACE = "PADOS_PRODUCT_WORKSPACE_ROOT"
_IN_HOME = re.compile(r"(.+?)[\\/]data[\\/](?:workspace|restored-\d{14}(?:[\\/].*)?)")
_KEEPS_RIGHTS = 0x8  # FILE_PERSISTENT_ACLS


def beside(program: Path) -> Path | None:
    """The data folder in the folder of a portable program, if its owner made one. An installed program has a record and never uses it."""
    folder = program / FOLDER
    return folder if folder.is_dir() and not (program / "install.txt").exists() else None


def is_beside_a_program(home: Path) -> bool:
    return (home.parent / "PADOS.exe").is_file() and beside(home.parent) is not None and home.name.casefold() == FOLDER.casefold()


def check_place(home: Path) -> None:
    """Two computers on one share would both write into the same database, and each would take the other's lock for an old one. A disk
    without rights (FAT, exFAT: many USB sticks) cannot keep other accounts out."""
    if sys.platform != "win32" or not is_beside_a_program(home):
        return
    if os.path.realpath(home).startswith("\\\\"):
        raise PostgresError("DATA_ON_NETWORK_FOLDER")
    if not _disk_keeps_rights(home):
        raise PostgresError("DATA_DISK_WITHOUT_RIGHTS")
    _make_private(home)
    try:
        with tempfile.TemporaryFile(dir=home):
            pass
    except OSError:  # a write-protected disk, or a folder of another account
        raise PostgresError("DATA_FOLDER_NOT_WRITABLE") from None


def keys_stayed_behind(home: Path) -> bool:
    """Windows keeps passwords and keys for one place on one computer. At a new place PADOS makes its own again, and the person has to
    enter those of the model services. Nobody was told yet."""
    return (home / "state" / _KEYS).is_file()


def remember_the_keys(home: Path) -> None:
    write_text(home / "state" / _KEYS, "{}\n")


def keys_were_told(home: Path) -> None:
    with contextlib.suppress(OSError):  # then it is said once more
        (home / "state" / _KEYS).unlink(missing_ok=True)


def _make_private(home: Path) -> None:
    """Data that was copied can be read by every account of the new place, and PADOS refuses its own store of sessions then. Data that was
    used on this disk with another account, as on another computer, cannot be opened at all."""
    try:
        take_for_account(home)
        closed = [folder for folder in closed_folders(home, repair=True) if not is_of_administrators(folder)]
    except PermissionError:
        closed = [home]
    except OSError:  # a write-protected disk
        raise PostgresError("DATA_FOLDER_NOT_WRITABLE") from None
    if closed:
        raise PostgresError("DATA_OF_ANOTHER_ACCOUNT")


def _disk_keeps_rights(folder: Path) -> bool:
    if sys.platform != "win32":
        return True
    import ctypes
    from ctypes import wintypes

    root, flags = ctypes.create_unicode_buffer(32768), wintypes.DWORD()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if not kernel32.GetVolumePathNameW(ctypes.c_wchar_p(os.path.realpath(folder)), root, len(root)) or \
            not kernel32.GetVolumeInformationW(root, None, 0, None, None, ctypes.byref(flags), None, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(flags.value & _KEEPS_RIGHTS)


def _place_before(home: Path, values: Mapping[str, str]) -> str | None:
    """Where the data was used last. Data that was used without this mark names its place in its settings."""
    known = (home_marker.read(home) or {}).get("place")
    found = _IN_HOME.fullmatch(values.get(_WORKSPACE, ""))
    return str(known) if known else found.group(1) if found else None


def _renamed(value: Any, before: str, home: Path) -> Any:
    """The same document with every path below ``before`` in its new place."""
    if isinstance(value, dict):
        return {key: _renamed(item, before, home) for key, item in value.items()}
    if isinstance(value, list):
        return [_renamed(item, before, home) for item in value]
    return (moved_folder(value, before, home) or value) if isinstance(value, str) else value


def _rename_in_files(home: Path, before: str) -> None:
    for name in _FILES:
        path = home / "config" / name
        if not path.is_file():
            continue
        document = json.loads(path.read_text(encoding="utf-8"))
        if (new := _renamed(document, before, home)) != document:
            write_text(path, json.dumps(new, indent=1, sort_keys=True) + "\n")


def _rename_in_databases(home: Path, before: str) -> None:
    from pados.config import get_settings
    from pados.install import database

    bootstrap(home)
    settings = get_settings()
    missing = {lane["lane"] for lane in database.check(settings).get("lanes", ()) if lane["state"] == database.LaneState.DATABASE_MISSING.value}
    names = {lane.name: lane.database for lane in database.managed_lanes(settings) if lane.name not in missing}
    try:
        rename_folder(settings, names, before, home)
    except BackupError:
        raise PostgresError("DATA_NOT_MOVED") from None


def follow(home: Path) -> bool:
    """With the database running. True: the data was somewhere else before, and now names this place."""
    marker = home_marker.read(home)
    if marker is None or not is_beside_a_program(home):
        return False
    values = read_config(config_file(home))
    before = _place_before(home, values)
    other = before is not None and os.path.normcase(os.path.realpath(before)) != os.path.normcase(os.path.realpath(home))
    if before is not None and other:
        _rename_in_databases(home, before)
        _rename_in_files(home, before)
        changes = {key: new for key, value in values.items() if (new := moved_folder(value, before, home)) is not None}
        if changes:
            update_config(home, changes)
        bootstrap(home)
    if marker.get("place") != str(home):
        write_text(home / home_marker.MARKER, json.dumps({**marker, "place": str(home)}) + "\n")
    return other
