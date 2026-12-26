# SPDX-License-Identifier: AGPL-3.0-only
"""May this PADOS use ``PADOS-Data`` beside its program? Only looked at, never changed, before the answer is yes.

A database runs code that lies in its own files, and the settings of PADOS name programs. So data that somebody else prepared is as
dangerous as a program of somebody else, and nothing in the folder can prove whose it is. What counts is a mark in Windows: the first
start at a place writes a random value into the folder and into the key store of this account, bound to this place. When the two do not
fit, the data came from somewhere else, and only the person can say that it is theirs (``pados.install.desktop``, a real window). Every
other door refuses with ``DATA_FROM_ANOTHER_PLACE``."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from enum import Enum
from pathlib import Path

from pados.connectivity.storage import store_lock
from pados.enterprise.key_store import PLACE, InstallationSecrets, scope_of
from pados.identity import private_folders
from pados.identity.long_paths import given
from pados.identity.private_folders import FolderOfAdministrators, closed_folders, is_of_administrators, take_for_account
from pados.install import home_marker
from pados.install.config_edit import write_text
from pados.install.home import config_file
from pados.install.local_postgres import PostgresError
from pados.install.moved_home import is_beside_a_program

# What the owner reads in a terminal. The page and the window say the same in both languages (``desktop_texts``).
MESSAGES = {
    "DATA_ON_NETWORK_FOLDER": "PADOS-Data lies in a network folder. Two computers could use the database at once and destroy it. "
                              "Put the folder of PADOS on a disk of this computer.",
    "DATA_DISK_WITHOUT_RIGHTS": "PADOS-Data lies on a disk without access rights (FAT or exFAT, as on many USB sticks). Other accounts "
                                "could read your data. Use a disk with NTFS.",
    "DATA_OF_ANOTHER_ACCOUNT": "PADOS-Data belongs to another account of Windows, for example one on another computer. Stop PADOS there, copy "
                               "(do not move) its folder to the disk, and copy it from the disk to a folder of this computer.",
    "DATA_FOLDER_NOT_WRITABLE": "PADOS cannot write into PADOS-Data. The disk is write-protected, or the folder belongs to another account. "
                                "Copy the folder of PADOS to a place where you may write.",
    "DATA_FOLDER_IS_A_LINK": "PADOS-Data, or something in it, is a link to another place, or has a name that ends with a dot or a space. Nothing "
                             "was changed. Remove it, or put the real folder there.",
    "DATA_PATH_NOT_USABLE": "Windows cannot use the path of something in PADOS-Data; the brackets name it. It is too long or damaged, or it is a link "
                            "that Linux (WSL) made. Nothing was changed. Shorten the names of its folders at the earlier place, delete the link, or check "
                            "the disk, and copy the folder again.",
    "DATA_WITH_UNFINISHED_UPDATE": "An update was interrupted in this data, and only the place where it ran can finish it. Nothing was changed. "
                                   "Put the folder back there, start PADOS once, stop it, and carry it again.",
    "DATA_FROM_ANOTHER_PLACE": "PADOS-Data was not used at this place before, so PADOS does not touch it. If it is yours, open PADOS.exe in the "
                               "folder of PADOS and answer the question there. PADOS-Data 不是在這個位置使用過的資料，PADOS 不會更動它。"
                               "如果是您自己的資料，請開啟 PADOS 資料夾中的 PADOS.exe，並回答畫面上的問題。",
}
_MARK = "used_here"
_KEEPS_RIGHTS = 0x8  # FILE_PERSISTENT_ACLS
_OTHER_SECONDS = 600.0  # another start looks through the whole folder, or makes its files private


class Place(Enum):
    NOT_BESIDE = "NOT_BESIDE"  # the usual folder, or one that PADOS_HOME or the setup names
    EMPTY = "EMPTY"
    KNOWN = "KNOWN"
    FROM_ANOTHER = "FROM_ANOTHER"


def judge(home: Path) -> Place:
    """Reads only. Two computers on one share would both write into the same database, and each would take the other's lock for an old
    one. A disk without rights (FAT, exFAT: many USB sticks) cannot keep other accounts out."""
    if sys.platform != "win32" or not is_beside_a_program(home):
        return Place.NOT_BESIDE
    if is_link(home):
        raise PostgresError("DATA_FOLDER_IS_A_LINK")
    if os.path.realpath(home).startswith("\\\\"):
        raise PostgresError("DATA_ON_NETWORK_FOLDER")
    if not _disk_keeps_rights(home):
        raise PostgresError("DATA_DISK_WITHOUT_RIGHTS")
    if not private_folders.may_be_ours(home):
        raise PostgresError("DATA_OF_ANOTHER_ACCOUNT")
    if not _names(home) - {home_marker.MODELS}:
        return Place.EMPTY
    if home_marker.read(home) is None and not config_file(home).is_file():
        raise PostgresError(home_marker.HomeNotEmpty.code)
    return Place.KNOWN if _is_known(home) else Place.FROM_ANOTHER


def is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _names(home: Path) -> set[str]:
    try:
        return {path.name.casefold() for path in home.iterdir()}
    except PermissionError:
        code = FolderOfAdministrators.code if is_of_administrators(given(home)) else "DATA_OF_ANOTHER_ACCOUNT"
        raise PostgresError(code) from None


def _is_known(home: Path) -> bool:
    mark, kept = str((home_marker.read(home) or {}).get(_MARK, "")), InstallationSecrets(home).get(PLACE)
    return bool(mark and kept) and hmac.compare_digest(mark.encode(), str(kept).encode())


def remember(home: Path) -> None:
    """The mark: in the folder and in Windows. After a stop between the two, the person is asked once more."""
    mark = secrets.token_hex(16)
    InstallationSecrets(home).set(PLACE, mark)
    marker = home_marker.read(home) or {"schema": home_marker.SCHEMA, "programs": []}
    write_text(home / home_marker.MARKER, json.dumps({**marker, _MARK: mark}) + "\n")


@contextmanager
def one_at_a_time(home: Path) -> Iterator[None]:
    """Two starts at the same moment, as after a double click, would each write a mark, and then the folder and Windows can keep different
    ones. The lock lies in the temporary folder of this account: before the yes nothing is written into the data folder."""
    lock = Path(tempfile.gettempdir()) / f"pados-place-{scope_of(home)}"
    try:
        with store_lock(lock, timeout=_OTHER_SECONDS):
            yield
    finally:
        with suppress(OSError):  # Windows deletes no file that another start has open
            lock.with_name(f"{lock.name}.lock").unlink()


def take_empty(home: Path) -> Place:
    """The first start at an empty folder. The caller has ``one_at_a_time``."""
    place = judge(home)
    if place is Place.EMPTY:
        make_private(home)
        home_marker.claim(home)
        remember(home)
    return place


def check(home: Path) -> Place:
    """For every door but the one that asks."""
    place = judge(home)
    if place is Place.FROM_ANOTHER:
        raise PostgresError("DATA_FROM_ANOTHER_PLACE")
    return place


def make_ready(home: Path) -> None:
    """Before PADOS works with data that is ours: nobody else may read it, and it can be written."""
    if check(home) is not Place.NOT_BESIDE:
        make_private(home)


def make_private(home: Path) -> None:
    """Data that was copied can be read by every account of the new place, and PADOS refuses its own store of sessions then. Data that was
    used on this disk with another account, as on another computer, cannot be opened at all: seen before anything is changed."""
    home = given(home)
    if any(not is_of_administrators(folder) for folder in closed_folders(home, repair=False)):
        raise PostgresError("DATA_OF_ANOTHER_ACCOUNT")
    try:
        take_for_account(home)
        closed = [folder for folder in closed_folders(home, repair=True) if not is_of_administrators(folder)]
        with tempfile.TemporaryFile(dir=home):
            pass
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
