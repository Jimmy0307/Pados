# SPDX-License-Identifier: AGPL-3.0-only
"""``PADOS-Data`` that came from another place, after the person said that it is theirs (``pados.install.data_place``).

What PADOS or PostgreSQL would run or load because the folder says so is taken out of use before anything starts:

- program copies: only a runtime that equals the program package, file by file, stays; everything else goes aside;
- the configuration of the database is written again from the text of PADOS;
- settings that name a program, or a file outside this folder, are left out until the person enters them again;
- MCP servers wait for a new permission, model servers and language servers for a new entry;
- the control token is a new one, and every file gets the access rights of the folder.

It does not make foreign data safe. What the database itself holds (settings of a database or role, functions, extensions, triggers) can
run code, and nothing here can judge that. Everything is repeatable; the mark of ``data_place`` is written last."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any

from pados.enterprise.key_store import scope_of
from pados.identity import private_folders
from pados.install import control_token, data_place, home_marker, local_postgres, moved_home
from pados.install.backup_places import parsed
from pados.install.config_edit import update_config, write_text
from pados.install.envfile import read_config
from pados.install.home import CONTROL_TOKEN_FILE, config_file
from pados.install.local_postgres import PostgresError
from pados.lifecycle.atomic_replace import replace_with_retry

_MANIFEST = "app/runtime-manifest.json"
_NOT_COUNTED = frozenset({_MANIFEST, ".installed"})  # as packages/cli/lib/runtime.js counts them
_VERSION, _DIGEST, _ASIDE = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,63}"), re.compile(r"[0-9a-f]{64}"), re.compile(r"before-\d{14}")
# Copies of programs, and records by which PADOS starts something again.
_PROGRAMS = ("cache", "language-servers", "factory-toolchains", "exclusive-inference")
_NAMES_A_PROGRAM = re.compile(r"PADOS_CLI_DEV.*|PADOS_(POSTGRES_DIR|RUNTIME_PACKAGE_DIR)|PADOS_(.+_)?"
                              r"(CLI|PYTHON|PYTHONPATH|COMMAND|EXECUTABLE|EXE|BIN|PROGRAM|TESSERACT_PATH|TESSDATA_DIR)")
_LOCAL = Path("data") / "local"
_LINK_DEPTH = 2  # above this PADOS makes every folder itself; below, a project may have links of its own


def _document(path: Path) -> dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def take_over(program: Path, home: Path) -> None:
    """Only after the yes of a person. ``program``: the folder of the program that asked, whose files PADOS.exe has checked."""
    _look_through(home)
    if _document(home / "runtime" / "current.json").get("pending") or (home / "state" / "database-exchange.json").exists():
        raise PostgresError("DATA_WITH_UNFINISHED_UPDATE")
    data_place.make_private(home)
    private_folders.inherit_below(home)
    aside = home / "runtime" / f"before-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}"
    try:
        _programs(program / "package" / "runtime", home, aside)
    except PermissionError:  # Windows moves no program that runs
        raise PostgresError("PADOS_BUSY") from None
    for cluster in (home / "data" / "postgres").glob("[0-9]*"):
        if (cluster / "PG_VERSION").is_file():
            local_postgres.own_configuration(cluster)
    left_out = _settings(home) + _entries(home, aside)
    _token(home, left_out)
    data_place.remember(home)


def _look_through(home: Path) -> None:
    """Before the first change: nothing that belongs to somebody else, and no link where PADOS writes."""
    try:
        if private_folders.foreign_below(home):
            raise PostgresError("DATA_OF_ANOTHER_ACCOUNT")
    except PermissionError:
        raise PostgresError("DATA_OF_ANOTHER_ACCOUNT") from None
    waiting = [(home, 0)]
    while waiting:
        folder, depth = waiting.pop()
        for path in folder.iterdir():
            if data_place.is_link(path):
                raise PostgresError("DATA_FOLDER_IS_A_LINK", path.relative_to(home).as_posix())
            if path.is_dir() and depth < _LINK_DEPTH and path.name != "workspace":
                waiting.append((path, depth + 1))
    if any(data_place.is_link(path) for path in (home / "data" / "postgres").glob("*/pg_tblspc/*")):
        raise PostgresError("DATA_FOLDER_IS_A_LINK", "pg_tblspc")


# -- programs ---------------------------------------------------------------------------------------------------------------
def _put_aside(path: Path, aside: Path) -> None:
    if not os.path.lexists(path):
        return
    aside.mkdir(parents=True, exist_ok=True)
    target = aside / path.name
    replace_with_retry(path, target if not target.exists() else aside / f"{path.name}-{os.urandom(3).hex()}")


def _programs(offered: Path, home: Path, aside: Path) -> None:
    runtime = home / "runtime"
    current = _document(runtime / "current.json")
    version = str(current.get("version", ""))
    directory = str(current.get("directory") or version)
    usable = all(_VERSION.fullmatch(item) and not _ASIDE.fullmatch(item) for item in (version, directory))
    kept = directory if usable and equals_the_package(offered, runtime / directory) else ""
    for path in sorted(runtime.iterdir()) if runtime.is_dir() else []:
        if path.name not in {kept, "current.json"} and not _ASIDE.fullmatch(path.name):
            _put_aside(path, aside)
    if usable:
        refused = [item for item in current.get("refused") or [] if isinstance(item, str) and _DIGEST.fullmatch(item)]
        write_text(runtime / "current.json", json.dumps(
            {"schema": "pados.cli.runtime-current.v1", "version": version, "directory": directory, "previous": None, "backup": None,
             "refused": refused, "history": []}, indent=2) + "\n")
    else:
        _put_aside(runtime / "current.json", aside)
    for name in _PROGRAMS:
        _put_aside(home / name, aside)


def equals_the_package(offered: Path, copy: Path) -> bool:
    """Every file is one of the package and there is no other: a manifest beside the files proves nothing, whoever changed them wrote it."""
    try:
        manifest = (offered / _MANIFEST).read_bytes()
        if (copy / _MANIFEST).read_bytes() != manifest:
            return False
        index = hashlib.sha256()
        for name in sorted(_files(copy)):
            raw = (copy / name).read_bytes()
            index.update(f"{name}\0{len(raw)}\0{hashlib.sha256(raw).hexdigest()}\n".encode())
        return bool(index.hexdigest() == json.loads(manifest)["files"]["digest"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _files(root: Path) -> list[str]:
    names = []
    for folder, inside, files in os.walk(root):
        paths = [Path(folder) / name for name in (*inside, *files)]
        if any(data_place.is_link(path) for path in paths):
            raise ValueError("LINK")
        names += [path.relative_to(root).as_posix() for path in paths if not path.is_dir()]
    return [name for name in names if name not in _NOT_COUNTED]


# -- settings and entries ---------------------------------------------------------------------------------------------------
def _outside(value: str, places: list[str]) -> bool:
    if not PureWindowsPath(value).drive and not value.startswith(("/", "\\")):
        return False
    path, roots = parsed(value), [parsed(place) for place in places]
    return ".." in path.parts or not any(type(root) is type(path) and path.is_relative_to(root) for root in roots)


def _settings(home: Path) -> list[str]:
    """Every setting is put into the environment of PADOS and of what it starts, so only those of PADOS stay."""
    if not config_file(home).is_file():
        return []
    values = read_config(config_file(home))
    places = [str(home), *moved_home.places_before(home, values)]
    dropped = sorted(name for name, value in values.items() if value and (
        not name.startswith("PADOS_") or _NAMES_A_PROGRAM.fullmatch(name) or _outside(value, places)))
    if dropped:
        update_config(home, dict.fromkeys(dropped), keep_copy=True)
    return dropped


def _change(path: Path, aside: Path, change: Callable[[dict[str, Any]], bool]) -> bool:
    """Change a file of JSON and keep the earlier one aside. One that cannot be read goes aside whole."""
    if not path.is_file():
        return False
    document = _document(path)
    try:
        if document and not change(document):
            return False
    except (AttributeError, TypeError):
        document = {}
    if not document:
        _put_aside(path, aside)
        return True
    aside.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, aside / path.name)
    write_text(path, json.dumps(document, indent=1, sort_keys=True) + "\n")
    return True


def _without_scanner(document: dict[str, Any]) -> bool:
    return document.pop("malware_scanner", None) is not None


def _servers_wait(document: dict[str, Any]) -> bool:
    waiting = [item for item in document.get("servers") or [] if item.get("command") and item.get("enabled", True)]
    for item in waiting:
        item["enabled"] = False
    return bool(waiting)


def _without_launch(document: dict[str, Any]) -> bool:
    launched = [item for item in document.get("providers") or [] if item.get("launch")]
    for item in launched:
        item["launch"] = None
    return bool(launched)


def _entries(home: Path, aside: Path) -> list[str]:
    """The names say where the person enters them again."""
    local = home / _LOCAL
    changed = [name for name, path, change in (
        ("malware_scanner (remote.json)", local / "remote" / "remote.json", _without_scanner),
        ("pados mcp server", local / "extensions" / "mcp-servers.json", _servers_wait),
        ("pados runtime", local / "providers.json", _without_launch)) if _change(path, aside, change)]
    if (local / "language-servers.json").is_file():
        _put_aside(local / "language-servers.json", aside)
        changed.append("pados language-server")
    return changed


# -- the control token ------------------------------------------------------------------------------------------------------
def _token(home: Path, left_out: list[str]) -> None:
    """Never the one that came with the data: whoever had the folder knows it."""
    here_before = control_token.stored(home) is not None
    (home / "config" / CONTROL_TOKEN_FILE).unlink(missing_ok=True)
    if not config_file(home).is_file():
        return
    keys = bool(read_config(config_file(home)).get(control_token.HASH_KEY)) and not here_before
    control_token.rotate(home)
    if left_out or keys:
        moved_home.leave_notice(home, keys=keys, left_out=left_out)


def earlier_places(home: Path) -> list[dict[str, str]]:
    """Where this data was used before: Windows keeps the passwords and keys of each place until somebody removes them there."""
    named = (home_marker.read(home) or {}).get("earlier") or []
    found = []
    for item in named if isinstance(named, list) else []:
        with contextlib.suppress(OSError, ValueError):
            found.append({"place": str(item), "entries": f"PADOS/{scope_of(Path(str(item)))}/"})
    return found


__all__ = ["earlier_places", "equals_the_package", "take_over"]
