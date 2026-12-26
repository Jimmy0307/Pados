# SPDX-License-Identifier: AGPL-3.0-only
"""Delete known files below a directory that another program may exchange at the same moment.

``fswalk`` pins a directory by its descriptor on POSIX. On Windows it looks at the real path once more before each deletion;
here the directories are also held open without the right to delete them, so Windows refuses to rename or replace them until
the files in them are gone. Only the directories above one file are open at a time, so a large tree needs few handles.
"""
from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from pados.lifecycle.fswalk import FileIdentity, FsPolicyError, PinnedDir, WalkStats, open_root, walk_files

_MAX_ENTRIES = 10_000_000

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _LIST_DIRECTORY = 0x1  # with no right at all Windows does not look at the share mode
    _SHARE_READ_WRITE, _OPEN_EXISTING = 0x3, 3
    _FOLDER_TOO, _THE_LINK_ITSELF = 0x02000000, 0x00200000
    _INVALID_HANDLE = ctypes.c_void_p(-1).value

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    @contextmanager
    def _hold(path: Path) -> Iterator[None]:
        handle = _kernel32.CreateFileW(str(path), _LIST_DIRECTORY, _SHARE_READ_WRITE, None, _OPEN_EXISTING,
                                       _FOLDER_TOO | _THE_LINK_ITSELF, None)
        if handle == _INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            _kernel32.CloseHandle(handle)
else:
    @contextmanager
    def _hold(path: Path) -> Iterator[None]:
        yield  # the descriptor of fswalk is enough


@contextmanager
def _held(top: Path, parts: tuple[str, ...]) -> Iterator[PinnedDir]:
    """``top`` and the directories below it, each one held before it is looked at. A link among them is refused."""
    with ExitStack() as stack:
        stack.enter_context(_hold(top))
        directory, path = stack.enter_context(open_root(top)), top
        for part in parts:
            path /= part
            stack.enter_context(_hold(path))
            directory = stack.enter_context(directory.child(part))
        yield directory


def known_files(root: Path) -> dict[str, FileIdentity]:
    """Which file each name below ``root`` (or ``root`` itself) is now, by its path from the directory above ``root``."""
    stats = WalkStats()
    prefix = f"{root.name}/" if root.is_dir() else ""
    found = {f"{prefix}{entry.relpath}": entry.identity for entry in walk_files(root, max_entries=_MAX_ENTRIES, stats=stats)}
    if stats.truncated or stats.unreadable:
        raise FsPolicyError("TREE_NOT_READ_WHOLE")
    return found


def unlink_known(top: Path, known: dict[str, FileIdentity]) -> bool:
    """Delete these files below ``top``. FALSE: one was no longer the same file; it and the rest were left.

    Each file is looked at directly before its deletion, but the deletion goes by name: a file that takes the name in that instant is
    deleted. Holding the folder open does not prevent this, on Windows or elsewhere."""
    folders: dict[tuple[str, ...], list[str]] = {}
    for relative in known:
        *parents, name = relative.split("/")
        folders.setdefault(tuple(parents), []).append(name)
    for parts, names in folders.items():
        with _held(top, parts) as directory:
            if not all(directory.unlink_verified(name, known["/".join((*parts, name))]) for name in names):
                return False
    return True


__all__ = ["known_files", "unlink_known"]
