# SPDX-License-Identifier: AGPL-3.0-only
"""What the launcher and the uninstaller do with ``PADOS_HOME`` itself."""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pados.enterprise import key_store
from pados.identity.long_paths import deep, given
from pados.identity.private_folders import closed_folders
from pados.install import control_token, home_marker, shared_files
from pados.install.home import config_file

# Folders that are for PADOS alone: what the program can make again, and each ``own_folder`` with the records of its work and
# what is made beside it.
_WHOLE = ("runtime", "cache", "state", "factory", "factory-drafts", "factory-toolchains", "factory-work", "project-checks",
          "language-servers", "exclusive-inference")
# What PADOS makes in the folders where the owner may keep something, too. Everything else stays.
_MADE = {
    "config": r"pados\.env|pados\.env\.before-.+|\.pados\.env\..+\.tmp|storage-profile\.json|control\.token|remote\.json|activation\.json|"
              r"key-names\.json",
    "data": r"postgres|artifacts|corpus|local|workspace|objects|remote|restored-\d{14}",
    "logs": r"postgres-setup\.log|(start|api|pados)-.+\.log",
    "backups": r"before-update-\d{14}-from-.+",
}
_ASIDE = re.compile(r"before-\d{14}")  # what came with a data folder and was not used (carried_data); laid out like the folder itself


class NotAPadosHome(ValueError):
    code = "NOT_A_PADOS_HOME"


def stop_file(home: Path) -> Path:
    return home / "state" / "desktop.stop"


def ask_pages_to_end(home: Path) -> None:
    """A launcher that still shows its page would keep files of the program folder open."""
    if (home / "state").is_dir():
        stop_file(home).write_text("stop", encoding="ascii")


def _is_ours(folder: Path, home: Path) -> bool:
    parts = folder.relative_to(home).parts
    return not parts or parts[0] in _WHOLE or (parts[0] in _MADE and (len(parts) == 1 or bool(re.fullmatch(_MADE[parts[0]], parts[1]))))


def open_folders(home: Path) -> list[Path]:
    """Gives the account its right on folders that an earlier start as administrator made, where this program may. Returns folders of
    PADOS that stay closed. What the owner or another program put there is none of our business, and no start could open it for good."""
    return [folder for folder in closed_folders(home, repair=True) if _is_ours(folder, home)]


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _writable_first(remove: Callable[..., Any], path: str, error: BaseException) -> None:
    """Git marks its files read-only, and Windows then refuses to delete them. A link is not followed: its target is not ours."""
    if not isinstance(error, PermissionError) or remove not in {os.unlink, os.rmdir} or _is_link(Path(path)):
        raise error
    if remove is os.unlink and shared_files.has_other_names(path):
        shared_files.delete_one_name(path)
        return
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    remove(path)


def _remove(path: Path) -> None:
    """A link is removed, never what it points to."""
    if _is_link(path):
        os.rmdir(path) if path.is_junction() else path.unlink()
    elif path.is_dir():
        shutil.rmtree(path, onexc=_writable_first)
    else:
        path.unlink(missing_ok=True)


def _clear(folder: Path, made: str) -> None:
    if _is_link(folder):
        _remove(folder)
        return
    if not folder.is_dir():
        return
    for path in list(folder.iterdir()):
        if re.fullmatch(made, path.name):
            _remove(path)
    if not any(folder.iterdir()):
        folder.rmdir()


def reachable(home: Path) -> bool:
    """False: nobody can say whether the data is there. Its disk or share is missing, or the folder above it, or what a link points to."""
    try:
        return home.exists() or (not os.path.lexists(home) and home.parent.is_dir())
    except OSError:
        return False


def forget_keys(home: Path) -> None:
    """The database password, the control token and the keys of model services of this installation."""
    try:
        key_store.delete_everything(home)
    except key_store.KeyStoreError as error:
        if not control_token.no_key_store(error):
            raise


def _delete_what_pados_made(home: Path) -> None:
    for name, made in _MADE.items():
        _clear(home / name, made)
    for name in _WHOLE:
        _remove(home / name)
    if _ASIDE.fullmatch(home.name) and not any(home.iterdir()):
        home.rmdir()


def delete(home: Path) -> list[str]:
    """Delete the data of this installation and its entries in the key store of the system: only in a folder that PADOS made
    itself, and only what PADOS makes there. Returns what stayed; the mark then stays, too."""
    if not home.exists():
        return []
    if _is_link(home) or home_marker.read(home) is None:
        raise NotAPadosHome(NotAPadosHome.code)
    config_file(home).unlink(missing_ok=True)  # first: half-deleted data is never started again
    forget_keys(home)  # while the folder is there: it says whose they are
    whole = Path(deep(given(home)))  # a project, and what was put aside from it, can have paths of any length
    for folder in (whole, *(path for path in whole.iterdir() if _ASIDE.fullmatch(path.name) and path.is_dir() and not _is_link(path))):
        _delete_what_pados_made(folder)
    left = sorted(path.relative_to(home).as_posix() for folder in home.iterdir() if folder.name != home_marker.MARKER
                  for path in (folder.iterdir() if folder.name in _MADE and not _is_link(folder) else (folder,)))
    if not left:
        (home / home_marker.MARKER).unlink()
        with contextlib.suppress(OSError):  # empty, and held by another program: no data stays
            home.rmdir()
    return left
