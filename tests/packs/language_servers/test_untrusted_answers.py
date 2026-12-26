# SPDX-License-Identifier: AGPL-3.0-only
"""Places and texts of a lying server, and what of a hostile project a server may see at all."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from windows_links import create_link_or_skip

from pados.packs.language_servers import project as project_module
from pados.packs.language_servers.answer import (
    AnswerInvalid,
    Outside,
    Place,
    Reader,
    clean,
    read_answer,
)
from pados.packs.language_servers.project import Project, SourceFile, read_project
from pados.packs.language_servers.words import reason
from pados.work_kinds.contract import ToolRefused

COPY = "C:\\Work Area\\tree\\project" if sys.platform == "win32" else "/work area/project"
LIBRARY = "C:\\srv\\pyright-1" if sys.platform == "win32" else "/srv/pyright-1"
BASE = "file:///" + quote(COPY.replace("\\", "/").lstrip("/"))
FILES = ("a.py", "中文/檔 案.py", "pkg/b#1.py", "100%.py")
GOOD: dict[str, Any] = {"state": "DONE", "detail": "", "encoding": "utf-16", "definition": [], "references": [], "problems": {}, "failed": [],
                        "unsettled": [], "unconfirmed": 0, "unusable": 0, "full": False, "asked_to_edit": 0, "errors": ""}


def reader(encoding: str = "utf-16") -> Reader:
    files = {path: SourceFile(path, "😀 = 1\nyy".encode()) for path in FILES}
    return Reader(Project(files, (), ()), encoding, COPY, LIBRARY)


@pytest.mark.parametrize("path", FILES)
def test_a_file_of_the_project_is_found_by_its_encoded_address(path: str) -> None:
    assert reader().path_of(f"{BASE}/{quote(path)}") == path
    assert reader().path_of(f"{BASE}/{quote(path, safe='')}") == path


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters and case are of Windows")
def test_the_spellings_of_windows_mean_the_same_file() -> None:
    for start in ("file:///c:/work%20area/tree/project", "file:///C%3A/Work%20Area/tree/project", "file:///c%3a/WORK%20AREA/TREE/PROJECT"):
        assert reader().path_of(f"{start}/A.PY") == "a.py"


@pytest.mark.parametrize("uri", [
    f"{BASE}/../project/a.py", f"{BASE}/%2e%2e/project/a.py", f"{BASE}/./a.py", f"{BASE}//a.py", f"{BASE}/a.py/", f"{BASE}/a.py::$DATA", f"{BASE}/a.py%00",
    f"{BASE}/a.py?q", f"{BASE}/a.py#f", f"{BASE}/%ff.py", f"{BASE}/100%.py", f"{BASE}/a.py%0", f"{BASE}/\ud800.py", f"{BASE}/other.py", BASE, f"{BASE}x/a.py", "file://server/share/a.py", "file:////server/share/a.py",
    "file://localhost/a.py", "file:a.py", "file:/a.py", "http://example.invalid/a.py", "untitled:Untitled-1", "", "a.py", "\\\\server\\share\\a.py",
    BASE.replace("file:///", "file:///%5C%5C%3F%5C") + "/a.py", BASE.replace("file:", "vscode:") + "/a.py"])
def test_every_other_address_is_outside_and_is_not_named(uri: str) -> None:
    assert reader().path_of(uri) is None
    assert reader().places([(uri, 4, 0, 4, 1)]) == ([], {(uri, 4, 0): Outside("", 5)}, 0)


def test_a_place_in_the_library_of_the_server_is_named_without_its_folder() -> None:
    library = "file:///" + LIBRARY.replace("\\", "/").lstrip("/")
    found = [(f"{library}/package/dist/typeshed/builtins.pyi", 0, 0, 0, 1), ("bundled:///libs/lib.\u202ees5.d.ts", 1, 0, 1, 1)]
    assert list(reader().places(found)[1].values()) == [Outside("dist/typeshed/builtins.pyi", 1), Outside("libs/lib.\\u202ees5.d.ts", 2)]


def test_lines_and_characters_become_the_ones_a_person_counts() -> None:
    uri = f"{BASE}/a.py"
    assert reader().places([(uri, 0, 3, 0, 4)])[0] == [Place("a.py", 1, 3, 1, 4)]  # the emoji is one character
    assert reader("utf-8").places([(uri, 0, 5, 0, 6)])[0] == [Place("a.py", 1, 3, 1, 4)]
    assert reader().places([(uri, 1, 0, 1, 500)])[0] == [Place("a.py", 2, 1, 2, 3)]  # past the end is the end
    assert reader().places([(uri, 7, 0, 7, 1), (uri, 1, 1, 0, 0), (uri, 1, 2, 1, 1)]) == ([], {}, 3)


@pytest.mark.parametrize("change", [
    {"state": "FINE"}, {"extra": 1}, {"definition": [["x", 0, 0, 0]]}, {"definition": [["x", -1, 0, 0, 0]]}, {"definition": [["x", 1.5, 0, 0, 0]]},
    {"definition": [["x", True, 0, 0, 0]]}, {"problems": {"a": [[0, 0, 0, 0, 9, "", ""]]}}, {"detail": "a b"}, {"unusable": 2**40}, {"encoding": "utf-7"}])
def test_an_answer_of_another_shape_is_no_answer(tmp_path: Path, change: dict[str, Any]) -> None:
    (tmp_path / "answer.json").write_text(json.dumps(GOOD), encoding="utf-8")
    assert read_answer(tmp_path / "answer.json").state == "DONE"
    (tmp_path / "answer.json").write_text(json.dumps({**GOOD, **change}), encoding="utf-8")
    with pytest.raises(AnswerInvalid):
        read_answer(tmp_path / "answer.json")


def test_an_answer_that_is_no_plain_file_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    place = tmp_path / "answer.json"
    with pytest.raises(AnswerInvalid):
        read_answer(place)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text(json.dumps(GOOD), encoding="utf-8")
    os.link(elsewhere, place)
    with pytest.raises(AnswerInvalid):
        read_answer(place)
    place.unlink()
    (tmp_path / "folder").mkdir()
    create_link_or_skip(tmp_path / "folder", place, directory=True)
    with pytest.raises(AnswerInvalid):
        read_answer(place)


def test_text_of_the_server_hides_folders_and_shows_what_is_invisible() -> None:
    shown = clean(f"in {COPY}/a.py \u202eevil\u200b\x1b[31m", 200, {Path(COPY): "<project>"})
    assert shown == "in <project>/a.py \\u202eevil\\u200b\\u001b[31m" and clean("x" * 50, 10) == "x" * 10 + "…"


# --- what is copied ----------------------------------------------------------------------------------------------------
def test_only_plain_source_files_of_the_language_are_taken(tmp_path: Path) -> None:
    root, outside = tmp_path / "project", tmp_path / "outside"
    texts = {"a.py": "a = 1", "src/B.PY": "b = 1", "pyrightconfig.json": "{}", "pyproject.toml": "", "tsconfig.json": "{}", ".env": "X=1", ".git/hooks/x.py": "x",
             "node_modules/x.py": "x", ".venv/x.py": "x", "myenv/pyvenv.cfg": "home = x", "myenv/Lib/x.py": "x", "conftest.pyc": "x", ".hidden/x.py": "x",
             "key.py": "x = '" + "AKIA" + "ABCDEFGHIJKLMNOP'", "big.py": "#" * (project_module.FILE_MAX + 1)}
    for name, text in texts.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    (root / "big5.py").write_bytes("# 中文".encode("big5"))
    outside.mkdir()
    (outside / "secret.py").write_text("s = 1", encoding="utf-8")
    create_link_or_skip(outside, root / "linked", directory=True)
    found = read_project(root, {".py", ".pyi"})
    assert sorted(found.files) == ["a.py", "src/B.PY"]
    assert dict(found.left_out) == {"key.py": "FILE_LOOKS_LIKE_IT_HOLDS_A_KEY", "big.py": "FILE_TOO_LARGE", "big5.py": "FILE_NOT_UTF8", "linked": "FOLDER_IS_A_LINK"}
    assert set(found.skipped) == {".git", ".hidden", ".venv", "myenv", "node_modules"}


def test_a_linked_file_is_named_and_not_read(tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("s = 1", encoding="utf-8")
    root = tmp_path / "project"
    root.mkdir()
    (root / "a.py").write_text("a = 1", encoding="utf-8")
    create_link_or_skip(tmp_path / "secret.txt", root / "linked.py", directory=False)
    found = read_project(root, {".py"})
    assert list(found.files) == ["a.py"] and found.left_out == (("linked.py", "FILE_IS_A_LINK"),)


def test_a_second_name_of_a_file_outside_is_named_and_not_read(tmp_path: Path) -> None:
    (tmp_path / "private.py").write_text("s = 1", encoding="utf-8")
    root = tmp_path / "project"
    root.mkdir()
    (root / "a.py").write_text("a = 1", encoding="utf-8")
    os.link(tmp_path / "private.py", root / "alias.py")
    found = read_project(root, {".py"})
    assert list(found.files) == ["a.py"] and found.left_out == (("alias.py", "FILE_HAS_A_SECOND_NAME"),)
    assert "hard link" in reason("FILE_HAS_A_SECOND_NAME", "en") and "硬連結" in reason("FILE_HAS_A_SECOND_NAME", "zh")
    (root / "a.py").unlink()
    with pytest.raises(ToolRefused, match="CODE_FILES_NOT_USABLE") as caught:  # not "there is no source file"
        read_project(root, {".py"})
    assert "alias.py" in caught.value.where


def test_the_state_names_every_file_and_a_limit_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ToolRefused, match="CODE_FILES_NOT_FOUND"):
        read_project(tmp_path, {".py"})
    (tmp_path / "a.py").write_bytes(b"\xef\xbb\xbfa = 1\r\nb")
    first = read_project(tmp_path, {".py"})
    assert first.files["a.py"].lines == ["a = 1", "b"] and first.files["a.py"].data.startswith(b"\xef\xbb\xbf")
    (tmp_path / "b.py").write_text("b", encoding="utf-8")
    assert read_project(tmp_path, {".py"}).digest != first.digest
    for limit in ("FILES_MAX", "LINES_MAX", "BYTES_MAX"):
        with monkeypatch.context() as small, pytest.raises(ToolRefused, match="CODE_FILES_TOO_MANY"):
            small.setattr(project_module, limit, 1)
            read_project(tmp_path, {".py"})
