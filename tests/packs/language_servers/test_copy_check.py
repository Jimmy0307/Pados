# SPDX-License-Identifier: AGPL-3.0-only
"""Whether the copy a server saw is still the one PADOS made, without following or waiting for anything the server put there."""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from windows_links import create_link_or_skip

from pados.packs.language_servers import copy_check
from pados.packs.language_servers.answer import AnswerInvalid, read_answer
from pados.packs.language_servers.copy_check import read_plain, untouched

FILES = {"a.py": b"target = 1\n", "sub/b.py": b"from a import target\n", "sub/deep/c.py": b"", "tsconfig.json": b"{}"}
linux = pytest.mark.skipif(sys.platform == "win32", reason="on Windows the server can not write into the copy")


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    made = tmp_path / "tree" / "project"
    for path, data in FILES.items():
        (made / path).parent.mkdir(parents=True, exist_ok=True)
        (made / path).write_bytes(data)
    return made


def in_time(work: Any) -> Any:
    """The answer of ``work``; a comparison that waits for a pipe fails here instead of holding the tests."""
    found: list[Any] = []
    thread = threading.Thread(target=lambda: found.append(work()), daemon=True)
    thread.start()
    thread.join(20)
    assert found, "it still waits"
    return found[0]


def test_the_copy_as_it_was_made(copy: Path) -> None:
    assert untouched(copy, FILES)


@pytest.mark.parametrize("path", ["a.py", "sub/b.py", "tsconfig.json"])
def test_other_bytes_a_missing_and_an_added_file(copy: Path, path: str) -> None:
    whole = FILES[path]
    (copy / path).write_bytes(b"x" * len(whole))
    assert not untouched(copy, FILES)
    (copy / path).unlink()
    assert not untouched(copy, FILES)
    (copy / path).write_bytes(whole)
    assert untouched(copy, FILES)
    (copy / path).with_name("extra.py").write_bytes(b"")
    assert not untouched(copy, FILES)


def test_an_added_empty_folder(copy: Path) -> None:
    (copy / "sub" / "new").mkdir()
    assert not untouched(copy, FILES)


def test_a_huge_file_is_not_read(copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with (copy / "a.py").open("r+b") as stream:
        stream.truncate(2**24)
    monkeypatch.setattr(copy_check.os, "read", lambda *_: pytest.fail("read"))
    assert not untouched(copy, {"a.py": FILES["a.py"]})


def test_a_folder_behind_a_link_is_not_followed(copy: Path, tmp_path: Path) -> None:
    os.rename(copy / "sub", tmp_path / "same")  # exactly the right content, but somewhere else
    create_link_or_skip(tmp_path / "same", copy / "sub", directory=True)
    assert not untouched(copy, FILES)


def test_the_whole_copy_behind_a_link_is_not_followed(copy: Path, tmp_path: Path) -> None:
    os.rename(copy, tmp_path / "same")
    create_link_or_skip(tmp_path / "same", copy, directory=True)
    assert not untouched(copy, FILES)


@linux
@pytest.mark.parametrize("what", ["pipe", "zero", "same", "closed"])
def test_a_file_that_is_none_ends_at_once(copy: Path, tmp_path: Path, what: str) -> None:
    place = copy / "a.py"
    os.rename(place, tmp_path / "same.py")
    if sys.platform != "win32" and what == "pipe":
        os.mkfifo(place)
    elif what == "closed":
        (tmp_path / "same.py").rename(place)
        os.chmod(copy / "sub", 0)
    else:
        place.symlink_to("/dev/zero" if what == "zero" else tmp_path / "same.py")
    try:
        assert in_time(lambda: untouched(copy, FILES)) is False or os.geteuid() == 0  # type: ignore[attr-defined,unused-ignore]
    finally:
        if what == "closed":
            os.chmod(copy / "sub", 0o700)


@linux
def test_a_file_exchanged_between_the_look_and_the_opening(copy: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever stood there before, the opened file is the one that is judged."""
    opening = os.open

    def _late(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if path == "a.py" and sys.platform != "win32":
            os.unlink(copy / "a.py")
            os.mkfifo(copy / "a.py")
        return opening(path, flags, *args, **kwargs)

    monkeypatch.setattr(copy_check.os, "open", _late)
    assert in_time(lambda: untouched(copy, FILES)) is False


def test_the_answer_is_read_the_same_way(tmp_path: Path) -> None:
    (tmp_path / "answer.json").write_bytes(b"12345")
    assert read_plain(tmp_path, "answer.json", 5) == b"12345"
    with pytest.raises(OSError):
        read_plain(tmp_path, "answer.json", 4)
    if sys.platform != "win32":
        os.mkfifo(tmp_path / "pipe.json")
        with pytest.raises(AnswerInvalid):
            read_answer(tmp_path / "pipe.json")
