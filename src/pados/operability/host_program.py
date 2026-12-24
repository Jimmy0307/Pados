# SPDX-License-Identifier: AGPL-3.0-only
"""Which program of this computer a bare name means. Every start of a host program goes through here.

Windows looks in the current folder before the PATH, and so does ``shutil.which``: a ``codex.cmd`` or ``git.exe`` in a
project somebody else wrote would run as soon as PADOS is used inside that folder. Here only absolute PATH entries count,
never the current folder, and never a folder of the project. When nobody named the project, it is the Git checkout that the
current folder belongs to. Folders the operator names for one purpose (``path``) are searched as they are.
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

# cmd.exe, which runs ``.cmd`` files, looks in the current folder for the programs they name, unless this is set.
NOT_THE_CURRENT_FOLDER = "NoDefaultCurrentDirectoryInExePath"
_DEVICE = re.compile(r"[\\/]{2}[?.][\\/]")


def _spellings(paths: Sequence[Path]) -> set[Path]:
    """Each path as written and behind its links. Asked again for every search: a link can change."""
    return {spelling for item in paths for spelling in (item.absolute(), item.resolve())}


def _below(path: Path, roots: set[Path]) -> bool:
    return bool(roots) and any(one.is_relative_to(root) for one in _spellings((path,)) for root in roots)


def lies_in(path: Path, folders: Sequence[Path]) -> bool:
    """Whether ``path``, as written or behind its links, is one of ``folders`` or below one."""
    return _below(path, _spellings(folders))


def _checkout() -> tuple[Path, ...]:
    """The Git checkout around the current folder. A home folder kept in Git is the person's own, not a project."""
    try:
        here, home = Path.cwd().resolve(), Path.home().resolve()
    except (OSError, RuntimeError):
        return ()
    root = next((folder for folder in (here, *here.parents) if os.path.lexists(folder / ".git")), None)
    return () if root is None or home.is_relative_to(root) else (root,)


def _usable(entry: str) -> bool:
    """A device path (``\\\\?\\``) is another spelling that no comparison with a folder would notice."""
    return bool(entry) and Path(entry).is_absolute() and not _DEVICE.match(entry)


def search_path(path: str, project: Sequence[Path] = ()) -> str:
    """A PATH without empty and relative entries, device paths and folders of the project."""
    roots = _spellings(project or _checkout())
    return os.pathsep.join(item for item in path.split(os.pathsep) if _usable(item) and not _below(Path(item), roots))


def _is_current(folder: Path) -> bool:
    """The system's own folder is none of a project's, and a Windows service starts there."""
    try:
        here = Path.cwd().resolve()
    except OSError:  # it was removed
        return False
    system = os.environ.get("SYSTEMROOT", "") if sys.platform == "win32" else ""
    return folder.resolve() == here and not (system and here.is_relative_to(Path(system).resolve()))


def _endings(name: str) -> list[str]:
    if sys.platform != "win32":
        return [""]
    known = [item.lower() for item in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if item]
    return [""] if Path(name).suffix.lower() in known else known


def find_program(name: str, *, project: Sequence[Path] = (), path: str | None = None) -> str | None:
    """The absolute place of the program, or None. ``path``: folders the operator or PADOS named, instead of the PATH."""
    if not name or Path(name).name != name or ":" in name:
        raise ValueError("PROGRAM_NAME_INVALID")
    named = path is not None
    entries = [item for item in (os.environ.get("PATH", os.defpath) if path is None else path).split(os.pathsep)
               if (Path(item).is_absolute() if named and item else _usable(item))]
    own = _spellings(project)
    skipped = own if named or project else _spellings(_checkout())
    for entry in entries:
        for end in _endings(name):
            found = Path(entry) / (name + end)
            # Where a folder really is, is asked only for one that has the program: a PATH can hold many slow network folders.
            if found.is_file() and os.access(found, os.X_OK) and not _below(found, own) \
                    and (named or not (_below(Path(entry), skipped) or _is_current(Path(entry)))):
                return str(found)
    return None


def host_environment(environment: Mapping[str, str], project: Sequence[Path] = ()) -> dict[str, str]:
    """``environment`` for a host program: what it starts itself is not looked for in the current folder or the project."""
    kept = {key: value for key, value in environment.items() if key.upper() not in ("PATH", NOT_THE_CURRENT_FOLDER.upper())}
    path = next((value for key, value in environment.items() if key.upper() == "PATH"), None)
    return {**kept, **({} if path is None else {"PATH": search_path(path, project)}),
            **({NOT_THE_CURRENT_FOLDER: "1"} if sys.platform == "win32" else {})}
