# SPDX-License-Identifier: AGPL-3.0-only
"""``PADOS-Data`` that came from another place, after the person said that it is theirs (``pados.install.data_place``).

Everything goes into ``before-<time>`` in the same folder, which no program reads, except what stands on the short lists here:

- in ``runtime`` a copy that equals the program package, file by file, under a name that PADOS writes;
- the database of this version, with a configuration written by PADOS;
- the settings that ``carried_settings`` allows, in a new file;
- the stores of projects and documents, backups, models, and files of plain data. A link in a project goes aside, too: it can lead anywhere.

Nothing in the folder decides what is trusted: not its mark, not its list of versions, not a path in its settings. The database is used as it
is and can run code: only the answer of the person keeps foreign data out, see PORTABLE-FOREIGN-DATA in the register. Everything is repeatable; the mark of ``data_place`` is written last."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pados.enterprise.key_store import scope_of
from pados.identity import private_folders
from pados.identity.long_paths import LONGEST, below, deep, given, is_link
from pados.install import carried_settings, control_token, data_place, home_marker, local_postgres, moved_home
from pados.install.config_edit import write_text
from pados.install.envfile import read_config
from pados.install.home import CONTROL_TOKEN_FILE, STORAGE_PROFILE_FILE, config_file, storage_profile_file
from pados.install.local_postgres import Cluster, Component, PostgresError
from pados.install.storage_profile import load_profile, write_profile
from pados.lifecycle.atomic_replace import replace_with_retry
from pados.owner_settings import OwnerSettingsError, stored_values

_MANIFEST = "app/runtime-manifest.json"
_NOT_COUNTED = frozenset({_MANIFEST, ".installed"})  # as packages/cli/lib/runtime.js counts them
_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,63}")
_NUMBERS = re.compile(r"\d{1,6}(\.\d{1,6}){1,3}([-+][0-9A-Za-z.+-]{1,40})?")
_NO_COPY = "not-here"  # the next step makes the copy from the package
_SETTINGS = "settings.json"

# What stays. The names of PADOS count in capital letters, too, because Windows finds them so; those with a time are written exactly so. Everything else goes aside, also what PADOS of a later version makes: then this list is to be changed.
_TOP = re.compile(r"(?i:config|data|backups|models|" + re.escape(home_marker.MARKER) + r")|before-\d{14}")
_DATA = re.compile(r"(?i:artifacts|corpus|workspace|objects|local|postgres)|restored-\d{14}")
_LOCAL = re.compile(r"settings\.json|record-deletions\.jsonl|rejected-content\.jsonl", re.IGNORECASE)
_CONFIG = re.compile(r"pados\.env", re.IGNORECASE)
_CLUSTER = re.compile(r"PG_VERSION|base|current_logfiles|global|log|pg_(commit_ts|dynshmem|hba\.conf|ident\.conf|logical|multixact|notify|replslot|serial|"
                      r"snapshots|stat|stat_tmp|subtrans|tblspc|twophase|wal|xact)|postgresql(\.auto)?\.conf", re.IGNORECASE)
_FOLDERS = re.compile(r"(?i:config|data|backups|models|artifacts|corpus|workspace|objects|local|postgres)|restored-\d{14}")
# PADOS makes these again, and the person has nothing to do.
_MADE_AGAIN = frozenset({"runtime", "cache", "logs", "state", "language-servers", "factory-toolchains", "exclusive-inference", "project-checks",
                         "model-downloads", "config/control.token", f"config/{STORAGE_PROFILE_FILE}"})
# Where the person enters the others again.
_ENTERED = {
    "providers.json": "pados runtime", "model-catalog.json": "pados model", "project-checks.json": "pados project check",
    "language-servers.json": "pados language-server", "compute-nodes.json": "pados node", "machines.json": "pados machine",
    "connectivity.json": "pados connectivity", "remote": "pados remote", "extensions": "pados mcp / pados skill", "identity": "pados device",
    "acceptance": "pados key"}
_IN_CONFIG = {"config/remote.json": "pados remote", "config/activation.json": "pados restore --switch-back"}
_IN_PROJECT = re.compile(r"(?i:data)/((?:(?i:workspace)|restored-\d{14}/(?i:projects))/[^/]+)/.+")  # as in _DATA; the second after "restore --activate"
_COPY = re.compile(r"restored-\d{14}")
_ASIDE = re.compile(r"before-\d{14}")
_LONGEST = LONGEST
_SETTING = re.compile(r"PADOS_[A-Z0-9_]{1,80}")


def take_over(program: Path, home: Path) -> None:
    """Only after the yes of a person. ``program``: the folder of the program that asked, whose files PADOS.exe has checked."""
    home = given(home)
    links = _look_through(home)
    if _document(home / "runtime" / "current.json").get("pending") or (home / "state" / "database-exchange.json").exists():
        raise PostgresError("DATA_WITH_UNFINISHED_UPDATE")
    values = read_config(config_file(home)) if config_file(home).is_file() else None
    cluster = _cluster(program, home)
    written = _written(home, cluster)
    data_place.make_private(home)
    try:
        private_folders.inherit_below(home, lambda path: _is_aside(path, home))
        for path in written:
            path.chmod(stat.S_IWRITE | stat.S_IREAD)  # from a disk that marks its files read-only
        if cluster is not None:
            local_postgres.own_configuration(cluster.data)
        _sort_out(program / "package" / "runtime", home, values, links)
        if values is not None:
            control_token.rotate(home)  # never the one that came with the data: whoever had the folder knows it
        data_place.remember(home)
    except PermissionError:  # all rights were seen before, so another program has a file open: Windows moves no program that runs
        raise PostgresError("PADOS_BUSY") from None


def _document(path: Path) -> dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


# -- before the first change ------------------------------------------------------------------------------------------------
def _is_aside(path: Path, home: Path) -> bool:
    """What an earlier take-over put aside is read by nobody. It is only carried and deleted."""
    return path.parent == home and _ASIDE.fullmatch(path.name) is not None


def _look_through(home: Path) -> list[Path]:
    """The links in projects. Refused: a link anywhere else, a name that Windows reads as another one, what belongs to somebody else, and a
    path that Windows cannot use, also the longer one that it would have in ``before-<time>``."""
    links, room, path = [], len(deep(home / "before-00000000000000")) - len(deep(home)), home
    try:
        for path, entry in below(home, lambda path: _is_aside(path, home)):
            if path.name.endswith((".", " ")) or (is_link(entry) and _project(path, home) is None):
                raise PostgresError("DATA_FOLDER_IS_A_LINK", path.relative_to(home).as_posix())
            if len(deep(path)) + room > _LONGEST:
                raise PostgresError("DATA_PATH_NOT_USABLE", path.relative_to(home).as_posix())
            if is_link(entry):
                links.append(path)
            elif private_folders.is_foreign(path):
                raise PostgresError("DATA_OF_ANOTHER_ACCOUNT")
    except PermissionError:
        raise PostgresError("DATA_OF_ANOTHER_ACCOUNT") from None
    except OSError:
        raise PostgresError("DATA_PATH_NOT_USABLE", path.relative_to(home).as_posix()) from None
    return sorted(links)


def _project(path: Path, home: Path) -> str | None:
    """The folder of the project that this lies in. One name can stand in the workspace and in a restored copy: the copy is named, too."""
    found = _IN_PROJECT.fullmatch(path.relative_to(home).as_posix())
    return re.sub(r"^(?i:workspace)/", "", found.group(1)) if found else None


def _cluster(program: Path, home: Path) -> Cluster | None:
    made = [path for path in (home / "data" / "postgres").glob("[0-9]*") if (path / "PG_VERSION").is_file()]
    if not made:
        return None
    cluster = Cluster(home, Component(program / "postgres"))
    if [path.name for path in made] != [cluster.programs.major]:
        raise PostgresError("POSTGRES_OTHER_VERSION_PRESENT")
    if cluster.process() is not None:
        raise PostgresError("PADOS_BUSY")
    return cluster


def _written(home: Path, cluster: Cluster | None) -> list[Path]:
    """The files that PADOS writes again or deletes in their place."""
    names = [home / home_marker.MARKER, config_file(home), home / "config" / CONTROL_TOKEN_FILE]
    names += [cluster.data / name for name in local_postgres.CONFIGURATION] if cluster is not None else []
    there = [path for path in names if path.exists()]
    for path in there:
        if not path.is_file():
            raise PostgresError("DATA_PATH_NOT_USABLE", path.relative_to(home).as_posix())
    return there


# -- what stays and what goes -----------------------------------------------------------------------------------------------
def _new_aside(home: Path) -> Path:
    now = int(datetime.now(UTC).strftime("%Y%m%d%H%M%S"))
    return next(path for number in range(now, now + 1000) if not os.path.lexists(path := home / f"before-{number}"))


def _sort_out(offered: Path, home: Path, values: dict[str, str] | None, links: Sequence[Path]) -> None:
    aside = _new_aside(home)
    (home / "config" / CONTROL_TOKEN_FILE).unlink(missing_ok=True)  # a secret that is of no use any more
    going = _going(home)
    kept, left_out = carried_settings.decide(home, values or {})
    marker = _marker(home, values or {})
    said = _said_before(home)
    projects = sorted({*(name for path in links if (name := _project(path, home))), *_projects_said_before(home)})
    left_out = sorted({*left_out, *said, *(name for path in going if (name := _shown(path.relative_to(home).as_posix())))})
    mode = _storage_mode(home)
    copy = _equal_copy(offered, home / "runtime")
    keys = bool((values or {}).get(control_token.HASH_KEY)) and control_token.stored(home) is None
    unfinished = home_marker.setup_unfinished(home)
    first = [home / name for name in ("runtime", "state")]  # what a running program holds; then the list, which must outlive a stop here
    for path in (item for item in first if item in going):
        _put_aside(path, home, aside)
    if left_out or keys or projects:
        moved_home.leave_notice(home, keys=keys, left_out=left_out, projects=projects)
    for path in (*(item for item in going if item not in first), *links):
        _put_aside(path, home, aside)
    _runtime(offered, home, aside, copy, str(_document(aside / "runtime" / "current.json").get("version", "")))
    if unfinished:
        (home / "state").mkdir(exist_ok=True)
        (home / home_marker.UNFINISHED).write_text("", encoding="ascii")
    write_text(home / home_marker.MARKER, json.dumps(marker) + "\n")
    if values is not None:
        (aside / "config").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(config_file(home), aside / "config" / config_file(home).name)
        write_text(config_file(home), "# Written by PADOS when this data came to a new place. The earlier file is in before-<time>/config.\n"
                   + "".join(f"{name}={value}\n" for name, value in kept.items()))
    if mode is not None:
        mode(storage_profile_file(home))


def _going(home: Path) -> list[Path]:
    """The allowed folders are looked into; of the stores of projects and documents, everything stays."""
    data = home / "data"
    lists = [(home, _TOP), (home / "config", _CONFIG), (data, _DATA), (data / "local", _LOCAL)]
    if (data / "postgres").is_dir():
        clusters = [path for path in (data / "postgres").iterdir() if path.name.isdigit() and (path / "PG_VERSION").is_file()]
        lists += [(data / "postgres", re.compile("|".join(path.name for path in clusters) or "(?!)")), *((path, _CLUSTER) for path in clusters)]
    going = []
    for folder, stays in lists:
        for path in sorted(folder.iterdir()) if folder.is_dir() else []:
            if not stays.fullmatch(path.name) or (_FOLDERS.fullmatch(path.name) and not path.is_dir()):
                going.append(path)
    settings = data / "local" / _SETTINGS
    return [*going, settings] if settings.is_file() and not _plain_settings(settings) else going


def _plain_settings(path: Path) -> bool:
    try:
        return all(carried_settings.is_plain(name, value) for name, value in stored_values(path).items())
    except (OwnerSettingsError, RecursionError):
        return False


def _shown(name: str) -> str | None:
    """What the person reads about something that went aside."""
    if name in _MADE_AGAIN or name.startswith("data/postgres/"):
        return None
    folder, _, last = name.rpartition("/")
    return _ENTERED.get(last, name) if folder == "data/local" else _IN_CONFIG.get(name, name)


def _said_before(home: Path) -> list[str]:
    """A take-over that was ended in the middle has left its list. Of the text in the folder only names that PADOS knows count."""
    known = {*_ENTERED.values(), *_IN_CONFIG.values(), *carried_settings.LEFT_OUT, *carried_settings.WRITTEN, *carried_settings.FOLDERS, *carried_settings.KEPT}
    return [item for item in (moved_home.notice(home) or {}).get("left_out", ()) if item in known]


def _projects_said_before(home: Path) -> list[str]:
    data = home / "data"
    copies = [path / "projects" for path in data.iterdir() if _COPY.fullmatch(path.name)] if data.is_dir() else []
    there = {path.name if folder.name == "workspace" else path.relative_to(data).as_posix()
             for folder in (data / "workspace", *copies) if folder.is_dir() for path in folder.iterdir()}
    return [item for item in (moved_home.notice(home) or {}).get("projects", ()) if item in there]


def _put_aside(path: Path, home: Path, aside: Path) -> None:
    """A link is renamed itself; Windows does not follow it then."""
    target = aside / path.relative_to(home)
    os.makedirs(deep(target.parent), exist_ok=True)
    replace_with_retry(deep(path), deep(target))


def _marker(home: Path, values: dict[str, str]) -> dict[str, Any]:
    """Written again. Earlier places are only text that is looked for in the databases, to put this folder in its place."""
    before = [place for place in moved_home.places_before(home, values) if _may_be_a_place(place, home)]
    earlier = [item for item in (home_marker.read(home) or {}).get("earlier") or [] if isinstance(item, str) and _may_be_a_place(item, home)]
    return {"schema": home_marker.SCHEMA, "programs": [], **({"place": before[0]} if before else {}),
            **({"moving": before[1:]} if before[1:] else {}), **({"earlier": earlier} if earlier else {})}


def _may_be_a_place(text: str, home: Path) -> bool:
    """Not a whole disk or share, and nothing that this folder lies in: the paths below that are not those of this data."""
    path = Path(text)
    return path.is_absolute() and len(path.parts) > 1 and ".." not in path.parts and not home.is_relative_to(path)


def _storage_mode(home: Path) -> Callable[[Path], object] | None:
    try:
        mode, _ = load_profile(storage_profile_file(home))
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return lambda path: write_profile(path, mode)


# -- the program copy -------------------------------------------------------------------------------------------------------
def _equal_copy(offered: Path, runtime: Path) -> str | None:
    folders = [path for path in sorted(runtime.iterdir()) if path.is_dir()] if runtime.is_dir() else []
    return next((path.name for path in folders if equals_the_package(offered, path)), None)


def _runtime(offered: Path, home: Path, aside: Path, copy: str | None, used: str) -> None:
    """``used``: the version that the folder names. It chooses no program. With another one than that of the package the usual update follows,
    with its question and its backup, and it refuses data of a later version."""
    own = str(_document(offered / _MANIFEST).get("package_version", ""))
    if copy is not None and used == own and _VERSION.fullmatch(own):
        (home / "runtime").mkdir()
        replace_with_retry(aside / "runtime" / copy, home / "runtime" / own)
        version, directory = own, own
    else:
        (home / "runtime").mkdir()
        version, directory = used if _NUMBERS.fullmatch(used) else "0.0.0", _NO_COPY
    write_text(home / "runtime" / "current.json", json.dumps(
        {"schema": "pados.cli.runtime-current.v1", "version": version, "directory": directory, "previous": None, "backup": None,
         "refused": [], "history": []}, indent=2) + "\n")


def equals_the_package(offered: Path, copy: Path) -> bool:
    """Every file is one of the package and there is no other: a manifest beside the files proves nothing, whoever changed them wrote it."""
    try:
        manifest = (offered / _MANIFEST).read_bytes()
        if (copy / _MANIFEST).read_bytes() != manifest:
            return False
        index = hashlib.sha256()
        for name in sorted(_files(copy)):
            raw = Path(deep(copy / name)).read_bytes()
            index.update(f"{name}\0{len(raw)}\0{hashlib.sha256(raw).hexdigest()}\n".encode())
        return bool(index.hexdigest() == json.loads(manifest)["files"]["digest"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _files(root: Path) -> list[str]:
    found = list(below(root))
    if any(is_link(entry) for _, entry in found):
        raise ValueError("LINK")
    names = [path.relative_to(root).as_posix() for path, entry in found if not entry.is_dir()]
    return [name for name in names if name not in _NOT_COUNTED]


def earlier_places(home: Path) -> list[dict[str, str]]:
    """Where this data was used before: Windows keeps the passwords and keys of each place until somebody removes them there."""
    named = (home_marker.read(home) or {}).get("earlier") or []
    found = []
    for item in named if isinstance(named, list) else []:
        with contextlib.suppress(OSError, ValueError):
            found.append({"place": str(item), "entries": f"PADOS/{scope_of(Path(str(item)))}/"})
    return found


__all__ = ["earlier_places", "equals_the_package", "take_over"]
