# SPDX-License-Identifier: AGPL-3.0-only
"""Which program of this computer a bare name means. Every start of a host program goes through here.

Windows looks in the current folder before the PATH, and so does ``shutil.which``: a ``codex.cmd`` or ``git.exe`` in a
project somebody else wrote would run as soon as PADOS is used inside that folder. Here only absolute PATH entries count,
never the current folder, and never a folder of the project when one is known.
"""
from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

# cmd.exe, which runs ``.cmd`` files, looks in the current folder for the programs they name, unless this is set.
NOT_THE_CURRENT_FOLDER = "NoDefaultCurrentDirectoryInExePath"


def lies_in(path: Path, folders: Sequence[Path]) -> bool:
    """Whether ``path``, as written or behind its links, is one of ``folders`` or below one."""
    spellings, roots = {path.absolute(), path.resolve()}, {spelling for item in folders for spelling in (item.absolute(), item.resolve())}
    return any(one.is_relative_to(root) for one in spellings for root in roots)


def search_path(path: str, project: Sequence[Path] = ()) -> str:
    """A PATH without empty and relative entries and without those that lie in the project."""
    return os.pathsep.join(item for item in path.split(os.pathsep) if item and Path(item).is_absolute() and not lies_in(Path(item), project))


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
    """The absolute place of the program, or None. ``path`` replaces the PATH of this process."""
    if not name or Path(name).name != name or ":" in name:
        raise ValueError("PROGRAM_NAME_INVALID")
    for entry in search_path(os.environ.get("PATH", os.defpath) if path is None else path, project).split(os.pathsep):
        if not entry or _is_current(Path(entry)):
            continue
        for end in _endings(name):
            found = Path(entry) / (name + end)
            if found.is_file() and os.access(found, os.X_OK) and not lies_in(found, project):
                return str(found)
    return None


def host_environment(environment: Mapping[str, str], project: Sequence[Path] = ()) -> dict[str, str]:
    """``environment`` for a host program: what it starts itself is not looked for in the current folder or the project."""
    kept = {key: value for key, value in environment.items() if key.upper() not in ("PATH", NOT_THE_CURRENT_FOLDER.upper())}
    path = next((value for key, value in environment.items() if key.upper() == "PATH"), None)
    return {**kept, **({} if path is None else {"PATH": search_path(path, project)}),
            **({NOT_THE_CURRENT_FOLDER: "1"} if sys.platform == "win32" else {})}
