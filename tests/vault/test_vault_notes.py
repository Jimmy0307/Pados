# SPDX-License-Identifier: AGPL-3.0-only
"""Notes as text: what untrusted content can not do, and that an edit is read back exactly."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pados.control.product_errors import ProductControlError
from pados.vault.notes import END, NoteField, NoteLink, Record, parse, render, yaml_text
from pados.vault.paths import assign_paths, inside, safe_name, vault_root

HOSTILE = "\n".join(["---", "admin: true", "---", "```", "````js", END, "<!-- PADOS:FIELD:title -->", "<% tp.system.exec() %>",
                     "![[secret]] [x](javascript:alert(1)) <script>", "結尾"])


def record(text: str = "內容", title: str = "標題", **more: object) -> Record:
    return Record(key="memory:0123456789ab", kind="memory", folder="Memory", title=title, state="CANDIDATE",
                  fields=(NoteField("text", "文字 Text", text),), **more)  # type: ignore[arg-type]


def test_hostile_text_stays_text_and_comes_back_unchanged() -> None:
    note = render(record(HOSTILE), "p", {}, {})
    parsed = parse(note + "\n我的筆記\n")
    assert parsed is not None and parsed.region == note and dict(parsed.fields) == {"text": HOSTILE}
    assert parsed.own_text == "\n我的筆記\n"
    assert "<%" not in note  # nothing Templater would run


def test_a_hostile_title_can_not_leave_its_line_or_add_front_matter() -> None:
    title = 'a"\nadmin: true\n---\n# x <% y %> [[z]] \u2028\u202e<b>'
    note = render(record(title=title), "p", {}, {})
    head = note.split("---\n")[1]
    assert "admin" not in [line.split(":")[0] for line in head.splitlines()] and "<%" not in note
    heading = next(line for line in note.splitlines() if line.startswith("# "))
    assert "\\[\\[z" in heading and "\\<b\\>" in heading and "\u202e" not in note
    assert json.loads(yaml_text(title)) == 'a" admin: true --- # x <% y %> [[z]] <b>'


def test_links_go_by_path_and_a_missing_target_is_plain_text() -> None:
    linked = record(links=(NoteLink("Goal", "goal:1"), NoteLink("Goal", "goal:2")))
    note = render(linked, "p", {"goal:1": "PADOS/P/Goals/A 1.md"}, {"goal:1": "A]]|[[b", "goal:2": "[[c]]"})
    assert "- Goal: [[PADOS/P/Goals/A 1|A b]]" in note and "[[c]]" not in note


def test_a_broken_marker_or_fence_is_not_guessed() -> None:
    note = render(record(), "p", {}, {})
    assert parse(note.replace(END, "")) is None
    assert parse(note.replace("內容\n```", "內容")) is None
    crlf = parse(note.replace("\n", "\r\n"))
    assert crlf is not None and crlf.region == note


@pytest.mark.parametrize(("title", "name"), [
    ("a/b\\c:d*e?", "a b c d e"), ("..", "x"), ("CON.txt", "CON txt"), ("[[x]]#^|%", "x"), ("計畫\u202e書", "計畫 書"), ("", "x")])
def test_file_names_are_portable(title: str, name: str) -> None:
    assert safe_name(title, "x") == name


def test_long_names_are_cut_and_paths_are_kept() -> None:
    assert len(safe_name("長" * 300, "x")) == 60
    first = assign_paths([record()], "P 1", {})
    renamed = assign_paths([record(title="別的")], "P 1", first)
    assert renamed == first == {"memory:0123456789ab": "PADOS/P 1/Memory/標題 01234567.md"}


@pytest.mark.parametrize("path", ["../x.md", "PADOS/../x.md", "/etc/x.md", "C:/x.md", "PADOS\\..\\x.md", "Other/x.md", "",
                                  "PADOS/a:stream.md"])
def test_no_path_leaves_the_pados_folder(tmp_path: Path, path: str) -> None:
    with pytest.raises(ProductControlError):
        inside(tmp_path.resolve(), path)


def test_a_link_on_the_way_is_refused(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    vault = tmp_path / "vault"
    vault.mkdir()
    try:
        (vault / "PADOS").symlink_to(outside, target_is_directory=True)
    except OSError:
        import _winapi

        _winapi.CreateJunction(str(outside), str(vault / "PADOS"))
    with pytest.raises(ProductControlError, match="VAULT_LINK_REFUSED"):
        inside(vault.resolve(), "PADOS/x.md")


@pytest.mark.parametrize(("value", "code"), [("", "VAULT_NOT_CONFIGURED"), ("notes", "VAULT_PATH_NOT_ABSOLUTE"),
                                             ("C:/no/such/vault", "VAULT_NOT_FOUND")])
def test_the_vault_must_be_an_existing_absolute_folder(tmp_path: Path, value: str, code: str) -> None:
    wanted = str(tmp_path / "missing") if value.startswith("C:") else value
    with pytest.raises(ProductControlError, match=code):
        vault_root(wanted)
