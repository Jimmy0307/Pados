# SPDX-License-Identifier: AGPL-3.0-only
"""What the launcher and the uninstaller do with ``PADOS_HOME`` itself."""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from pados.enterprise import key_store
from pados.identity.long_paths import deep, given
from pados.identity.private_folders import closed_folders
from pados.install import control_token, home_marker, in_use, shared_files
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
WAIT_SECONDS = 30.0  # for a program that uses a file of the data, a virus scanner for example
_ASIDE = re.compile(r"before-\d{14}")  # what came with a data folder and was not used (carried_data); laid out like the folder itself


class NotAPadosHome(ValueError):
    code = "NOT_A_PADOS_HOME"


class DataInUse(ValueError):
    """Another program uses ``detail``, a file of the data. Nothing was deleted."""

    code = "FILE_IN_USE"

    def __init__(self, detail: str) -> None:
        super().__init__(self.code)
        self.detail = detail


class PartlyDeleted(DataInUse):
    """The deletion ended at ``detail``, for example because a program took the file a moment before. PADOS does not start with the rest;
    the same command deletes it."""

    code = "DATA_PARTLY_DELETED"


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


def _made_in(folder: Path, made: str) -> list[Path]:
    if _is_link(folder):
        return [folder]
    return [path for path in folder.iterdir() if re.fullmatch(made, path.name)] if folder.is_dir() else []


def _clear(folder: Path, made: str) -> None:
    for path in _made_in(folder, made):
        _remove(path)
    if folder.is_dir() and not any(folder.iterdir()):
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


def _folders(home: Path) -> list[Path]:
    """The data folder and what was put aside in it, both laid out alike."""
    whole = Path(deep(given(home)))  # a project, and what was put aside from it, can have paths of any length
    return [whole, *(path for path in whole.iterdir() if _ASIDE.fullmatch(path.name) and path.is_dir() and not _is_link(path))]


def _what_goes(home: Path) -> Iterator[Path]:
    """Everything that ``delete`` deletes."""
    for folder in _folders(home):
        for name, made in _MADE.items():
            yield from _made_in(folder / name, made)
        yield from (folder / name for name in _WHOLE if os.path.lexists(folder / name))


def _name_in(home: Path, path: str | Path) -> str:
    with contextlib.suppress(ValueError):
        return Path(path).relative_to(deep(given(home))).as_posix()
    return Path(path).name


def _begin(home: Path) -> None:
    """After this PADOS never starts with the data again. Before it, everything is looked at: in use now would mean half deleted."""
    used = in_use.wait_until_free(lambda: _what_goes(home), WAIT_SECONDS)
    if used is not None:
        raise DataInUse(_name_in(home, used))
    settings = config_file(home)
    if _is_link(settings.parent):
        settings = settings.parent  # the file behind it is not ours; without the link PADOS does not find it either
    try:
        _remove(settings)
    except OSError as error:
        if in_use.refused_by_use(error):
            raise DataInUse(_name_in(home, settings)) from error
        raise


def delete(home: Path) -> list[str]:
    """Delete the data of this installation and its entries in the key store of the system: only in a folder that PADOS made
    itself, and only what PADOS makes there. Returns what stayed; the mark then stays, too. ``DataInUse``: nothing was deleted."""
    if not home.exists():
        return []
    if _is_link(home) or home_marker.read(home) is None:
        raise NotAPadosHome(NotAPadosHome.code)
    _begin(home)
    try:
        return _delete_the_rest(home)
    except OSError as error:
        raise PartlyDeleted(_name_in(home, error.filename or home)) from error


def _delete_the_rest(home: Path) -> list[str]:
    forget_keys(home)  # while the folder is there: it says whose they are
    for folder in _folders(home):
        _delete_what_pados_made(folder)
    left = sorted(path.relative_to(home).as_posix() for folder in home.iterdir() if folder.name != home_marker.MARKER
                  for path in (folder.iterdir() if folder.name in _MADE and not _is_link(folder) else (folder,)))
    if not left:
        (home / home_marker.MARKER).unlink()
        with contextlib.suppress(OSError):  # empty, and held by another program: no data stays
            home.rmdir()
    return left
