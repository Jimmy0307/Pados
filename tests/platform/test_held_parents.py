# SPDX-License-Identifier: AGPL-3.0-only
"""A parent folder that ``WindowsWorkspaceFS`` holds can not be exchanged for a junction while a file below it is read or written.

Windows looks at the share mode of a handle only when the handle has a right to the data: a handle without one holds nothing."""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from pados.execution import safe_fs
from pados.execution.safe_fs import SafeFSError, workspace_fs

if sys.platform != "win32":
    pytest.skip("WINDOWS_NATIVE_SUITE", allow_module_level=True)

import _winapi

_SHARING_VIOLATION = 32


@pytest.fixture
def layout(tmp_path: Path) -> tuple[Path, Path]:
    root, outside = (tmp_path / "workspace").resolve(), (tmp_path / "outside").resolve()
    (root / "nested" / "deeper").mkdir(parents=True)
    outside.mkdir()
    (root / "nested" / "deeper" / "b.txt").write_bytes(b"nested")
    (outside / "b.txt").write_bytes(b"outside")
    return root, outside


class Exchange:
    """What another program does: the folder gets another name, and a junction to ``outside`` takes its place."""

    def __init__(self, folder: Path, outside: Path) -> None:
        self.folder, self.outside, self.refused = folder, outside, 0

    def __call__(self) -> None:
        try:
            os.rename(self.folder, f"{self.folder}-away")
        except OSError as error:
            self.refused = error.winerror or 0
        else:
            _winapi.CreateJunction(str(self.outside), str(self.folder))


def _after(monkeypatch: pytest.MonkeyPatch, act: Callable[[], None]) -> None:
    """``act`` runs when all parents are open and nothing else is."""
    walk = safe_fs.WindowsWorkspaceFS._walk_parents

    def walked(self: Any, parts: list[str], *, create: bool) -> Any:
        found = walk(self, parts, create=create)
        act()
        return found

    monkeypatch.setattr(safe_fs.WindowsWorkspaceFS, "_walk_parents", walked)


def _before(monkeypatch: pytest.MonkeyPatch, call: str, act: Callable[..., None]) -> None:
    """``act`` runs right before this call of Windows, with what the call is given."""
    windows = safe_fs._kernel32

    class Between:
        def __getattr__(self, name: str) -> Any:
            if name != call:
                return getattr(windows, name)
            return lambda *given: (act(*given), getattr(windows, name)(*given))[1]

    monkeypatch.setattr(safe_fs, "_kernel32", Between())


@pytest.mark.parametrize("held", ["nested/deeper", "nested", "."])
def test_a_held_parent_can_not_be_renamed(layout: tuple[Path, Path], held: str) -> None:
    root, _ = layout
    folder = root / held
    walked = workspace_fs(root)._walk_parents([*Path(held).parts, "x.txt"], create=False)  # type: ignore[union-attr]
    assert walked is not None
    try:
        with pytest.raises(OSError) as refused:
            os.rename(folder, f"{folder}-away")
    finally:
        for handle in walked[0]:
            safe_fs._kernel32.CloseHandle(handle)
    assert refused.value.winerror == _SHARING_VIOLATION
    os.rename(folder, f"{folder}-away")  # afterwards it is free again


def test_an_exchange_before_the_file_is_opened_for_reading(layout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    root, outside = layout
    exchange = Exchange(root / "nested" / "deeper", outside)
    _after(monkeypatch, exchange)
    assert workspace_fs(root).read_file("nested/deeper/b.txt") == b"nested"
    assert exchange.refused == _SHARING_VIOLATION


@pytest.mark.parametrize("name", ["b.txt", "new.txt"])
def test_an_exchange_before_a_file_is_written_makes_nothing_outside(layout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
                                                                    name: str) -> None:
    root, outside = layout
    exchange, seen = Exchange(root / "nested" / "deeper", outside), []
    _after(monkeypatch, exchange)
    _before(monkeypatch, "FlushFileBuffers", lambda *_: seen.extend(os.listdir(outside)))
    _before(monkeypatch, "DeleteFileW", lambda *_: seen.extend(os.listdir(outside)))
    workspace_fs(root).write_file(f"nested/deeper/{name}", b"written")
    assert set(seen) == {"b.txt"} and exchange.refused == _SHARING_VIOLATION
    assert (root / "nested" / "deeper" / name).read_bytes() == b"written" and (outside / "b.txt").read_bytes() == b"outside"


def test_an_exchange_before_the_written_file_gets_its_name_replaces_nothing_outside(layout: tuple[Path, Path],
                                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """The last step goes by the path alone: no check comes after it. Only the held parents stand between it and the other folder."""
    root, outside = layout
    exchange = Exchange(root / "nested" / "deeper", outside)

    def act(temporary: str, *_: Any) -> None:
        exchange()
        (outside / os.path.basename(temporary)).write_bytes(b"of the other program")

    _before(monkeypatch, "MoveFileExW", act)
    workspace_fs(root).write_file("nested/deeper/b.txt", b"written")
    assert (outside / "b.txt").read_bytes() == b"outside" and exchange.refused == _SHARING_VIOLATION
    assert (root / "nested" / "deeper" / "b.txt").read_bytes() == b"written"


@pytest.mark.parametrize("folder", [".", "nested", "nested/deeper"])
def test_a_folder_can_not_be_exchanged_while_it_is_listed(layout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, folder: str) -> None:
    root, outside = layout
    exchange, scan = Exchange(root / folder, outside), os.scandir

    def scanned(path: Any) -> Any:
        if str(path) == str(root / folder):
            exchange()
        return scan(path)

    monkeypatch.setattr(safe_fs.os, "scandir", scanned)
    assert workspace_fs(root).list_regular_files() == {"nested/deeper/b.txt"}
    assert exchange.refused == _SHARING_VIOLATION


def test_a_folder_exchanged_before_its_turn_is_not_listed(layout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    root, outside = layout
    exchange, hold = Exchange(root / "nested", outside), safe_fs._hold

    def held(path: str) -> int | None:
        if path == str(root / "nested"):
            exchange()
        return hold(path)

    monkeypatch.setattr(safe_fs, "_hold", held)
    with pytest.raises(SafeFSError, match="SAFE_FS_LINK_REJECTED"):
        workspace_fs(root).list_regular_files()
    assert exchange.refused == 0


@pytest.mark.parametrize("ask", ["read_file", "is_regular_file"])
def test_a_missing_folder_leaves_no_handle_open(layout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, ask: str) -> None:
    opened, closed, hold = [], [], safe_fs._hold

    def held(path: str) -> int | None:
        handle = hold(path)
        opened.extend([handle] if handle is not None else [])
        return handle

    monkeypatch.setattr(safe_fs, "_hold", held)
    _before(monkeypatch, "CloseHandle", closed.append)
    assert not getattr(workspace_fs(layout[0]), ask)("nested/missing/x.txt")
    assert len(opened) == 2 and sorted(closed) == sorted(opened)


@pytest.fixture
def denied(layout: tuple[Path, Path]) -> Iterator[Callable[[str], Path]]:
    """Takes rights to the folder ``nested/deeper`` away from everybody, until the end of the test."""
    folder = layout[0] / "nested" / "deeper"

    def deny(rights: str) -> Path:
        subprocess.run(["icacls", str(folder), "/deny", f"*S-1-1-0:({rights})"], check=True, capture_output=True)
        return folder

    yield deny
    for there in (folder, Path(f"{folder}-away")):  # the second: the exchange was not refused
        if there.exists():
            subprocess.run(["icacls", str(there), "/remove:d", "*S-1-1-0"], check=True, capture_output=True)


@pytest.mark.parametrize(("rights", "missing"), [("RD", "list"), ("X", "traverse")])
def test_a_folder_with_only_one_of_the_two_rights_is_used_and_held(layout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
                                                                   denied: Callable[[str], Path], rights: str, missing: str) -> None:
    exchange = Exchange(denied(rights), layout[1])
    if missing == "list":
        with pytest.raises(PermissionError):
            os.listdir(exchange.folder)
    _after(monkeypatch, exchange)
    fs = workspace_fs(layout[0])
    fs.write_file("nested/deeper/b.txt", b"written")
    assert fs.read_file("nested/deeper/b.txt") == b"written" and exchange.refused == _SHARING_VIOLATION


def test_a_folder_that_can_not_be_held_is_refused(layout: tuple[Path, Path], denied: Callable[[str], Path]) -> None:
    denied("RD,X")
    with pytest.raises(SafeFSError, match="SAFE_FS_OPEN_FAILED:5"):
        workspace_fs(layout[0]).read_file("nested/deeper/b.txt")
