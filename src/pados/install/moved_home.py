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
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pados.install import home_marker
from pados.install.backup_errors import BackupError
from pados.install.backup_places import moved_folder, rename_folder
from pados.install.config_edit import update_config, write_text
from pados.install.envfile import bootstrap, read_config
from pados.install.home import config_file
from pados.install.local_postgres import PostgresError

FOLDER = "PADOS-Data"
_KEYS = "new-place.json"
_MOST_PLACES = 20
# Settings that hold full paths. A record that is sealed or signed is not among them.
_FILES = ("config/remote.json", "config/activation.json", *(f"data/local/{name}" for name in (
    "providers.json", "settings.json", "model-catalog.json", "project-checks.json", "compute-nodes.json", "machines.json", "connectivity.json",
    "remote/remote.json", "extensions/mcp-servers.json")))
_WORKSPACE = "PADOS_PRODUCT_WORKSPACE_ROOT"
_IN_HOME = re.compile(r"(.+?)[\\/]data[\\/](?:workspace|restored-\d{14}(?:[\\/].*)?)")


def beside(program: Path) -> Path | None:
    """The data folder in the folder of a portable program, if its owner made one. An installed program has a record and never uses it."""
    folder = program / FOLDER
    return folder if folder.is_dir() and not (program / "install.txt").exists() else None


def is_beside_a_program(home: Path) -> bool:
    return (home.parent / "PADOS.exe").is_file() and beside(home.parent) is not None and home.name.casefold() == FOLDER.casefold()


def notice(home: Path) -> dict[str, Any] | None:
    """What the person has to know about a new place, as long as nobody was told. ``keys``: Windows keeps passwords and keys for one place on
    one computer; PADOS makes its own again, and those of the model services are entered again. ``left_out``: settings that wait. ``projects``, when there are
    some: links in them were put aside, as the packages of a project often are."""
    try:
        said = json.loads((home / "state" / _KEYS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(said, dict):
        return None
    projects = [str(item) for item in said.get("projects") or []]
    return {"keys": bool(said.get("keys")), "left_out": [str(item) for item in said.get("left_out") or []],
            **({"projects": projects} if projects else {})}


def leave_notice(home: Path, *, keys: bool, left_out: Sequence[str] = (), projects: Sequence[str] = ()) -> None:
    (home / "state").mkdir(exist_ok=True)
    write_text(home / "state" / _KEYS, json.dumps({"keys": keys, "left_out": list(left_out), "projects": list(projects)}) + "\n")


def was_told(home: Path) -> None:
    with contextlib.suppress(OSError):  # then it is said once more
        (home / "state" / _KEYS).unlink(missing_ok=True)


def places_before(home: Path, values: Mapping[str, str]) -> list[str]:
    """Where the data was used, the last place first, and the places of moves that were begun and never finished: a part of the paths can
    name each of them. Data that was used without this mark names its place in its settings."""
    marker, found = home_marker.read(home) or {}, _IN_HOME.fullmatch(values.get(_WORKSPACE, ""))
    begun = marker.get("moving") or []
    known = [marker.get("place") or (found.group(1) if found else None), *(begun if isinstance(begun, list) else [])]
    here = os.path.normcase(str(home))  # as it is written: a letter of ``subst`` can be gone tomorrow
    return [str(item) for item in dict.fromkeys(known) if item and os.path.normcase(str(item)) != here]


def _renamed(value: Any, before: str, home: Path) -> Any:
    """The same document with every path below ``before`` in its new place."""
    if isinstance(value, dict):
        return {key: _renamed(item, before, home) for key, item in value.items()}
    if isinstance(value, list):
        return [_renamed(item, before, home) for item in value]
    return (moved_folder(value, before, home) or value) if isinstance(value, str) else value


def _rename_in_files(home: Path, before: str) -> None:
    for name in _FILES:
        path = home / name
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


def _note(home: Path, **changes: Any) -> None:
    marker = {**(home_marker.read(home) or {}), **changes}
    write_text(home / home_marker.MARKER, json.dumps({key: value for key, value in marker.items() if value}) + "\n")


def follow(home: Path) -> bool:
    """With the database running. True: the data was somewhere else before, and now names this place. The move is noted before its first
    change, so that whatever it left half done is found from here and from every other place."""
    marker = home_marker.read(home)
    if marker is None or not is_beside_a_program(home):
        return False
    before = places_before(home, read_config(config_file(home)))
    if before:
        begun = marker.get("moving") or []
        _note(home, moving=list(dict.fromkeys([*begun, *before, str(home)])))
        for place in before:
            _rename_in_databases(home, place)
            _rename_in_files(home, place)
            values = read_config(config_file(home))
            changes = {key: new for key, value in values.items() if (new := moved_folder(value, place, home)) is not None}
            if changes:
                update_config(home, changes)
        bootstrap(home)
    if before or marker.get("place") != str(home):
        earlier = [item for item in dict.fromkeys([*before, *(marker.get("earlier") or [])]) if item != str(home)]
        _note(home, place=str(home), moving=None, earlier=earlier[:_MOST_PLACES])
    return bool(before)
