from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from pados.extensions.store import ExtensionError
from pados.extensions.terminal import printable_text
from pados.skills.document import parse_skill
from pados.skills.store import SkillStore

ONE = "11111111-1111-4111-8111-111111111111"
TWO = "22222222-2222-4222-8222-222222222222"
TEXT = """---
name: careful-review
version: 1.0.0
purpose: Look for data loss first
inputs: the change, the task
requires:
licence: MIT
source: https://example.org/careful-review
---
Read the whole change.\u3000先看刪除。
"""


def refused(call: Any, *args: Any) -> str:
    with pytest.raises(ExtensionError) as caught:
        call(*args)
    return caught.value.code


def write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))
    return path


def test_a_skill_is_read() -> None:
    facts, body = parse_skill(TEXT.replace("\n", "\r\n").encode())
    assert facts.inputs == ("the change", "the task") and facts.requires == () and body.startswith("Read the whole")


@pytest.mark.parametrize(("old", "new", "code"), [
    ("---\nname", "name", "SKILL_FORMAT_INVALID"), ("version: 1.0.0", "version: latest", "SKILL_VERSION_INVALID"),
    ("licence: MIT\n", "", "SKILL_FORMAT_INVALID"), ("licence: MIT", "allowed-tools: Bash", "SKILL_FORMAT_INVALID"),
    ("name: careful-review", "name: ../../x", "SKILL_NAME_INVALID"), ("requires:", "requires: shell", "SKILL_CAPABILITY_INVALID"),
    ("whole", "whole\u200b", "SKILL_HAS_HIDDEN_CHARACTERS"), ("whole", "\u202ewhole", "SKILL_HAS_HIDDEN_CHARACTERS"),
    ("whole", "\U000e0041", "SKILL_HAS_HIDDEN_CHARACTERS"), ("whole", "\x1b[2J", "SKILL_HAS_HIDDEN_CHARACTERS"),
    ("whole", "ghp_" + "a1B2" * 9, "SKILL_CONTAINS_KEY_VALUE"), ("whole", "x" * 40_000, "SKILL_TOO_LARGE"),
    ("name: careful-review", "name: a\nname: b", "SKILL_FORMAT_INVALID"),
], ids=range(13))
def test_refused_files(old: str, new: str, code: str) -> None:
    assert refused(parse_skill, TEXT.replace(old, new, 1).encode()) == code


def test_a_skill_is_usable_only_where_a_person_enabled_exactly_this_text(tmp_path: Path) -> None:
    store = SkillStore(tmp_path / "x")
    entry = store.add(write(tmp_path / "s.md", TEXT))
    assert refused(store.text_for, "careful-review", entry.sha256, ONE) == "SKILL_NOT_ENABLED"
    assert refused(store.enable, "careful-review", "0" * 64, ONE) == "SKILL_CHANGED"
    store.enable("careful-review", entry.sha256, ONE)
    assert "Read the whole" in store.text_for("careful-review", entry.sha256, ONE)
    assert refused(store.text_for, "careful-review", entry.sha256, TWO) == "SKILL_NOT_ENABLED"
    store.disable("careful-review", ONE)
    assert refused(store.text_for, "careful-review", entry.sha256, ONE) == "SKILL_NOT_ENABLED"


def test_a_new_text_needs_a_new_approval(tmp_path: Path) -> None:
    store, file = SkillStore(tmp_path / "x"), write(tmp_path / "s.md", TEXT)
    old = store.add(file)
    store.enable("careful-review", old.sha256, ONE)
    write(file, TEXT.replace("whole", "first half of the"))
    assert store.original_changed(old) and "whole" in store.text_for("careful-review", old.sha256, ONE)
    assert refused(store.add, file) == "SKILL_VERSION_HAS_ANOTHER_TEXT"
    write(file, TEXT.replace("whole", "first half of the").replace("1.0.0", "1.1.0"))
    new = store.add(file)
    assert new.state(ONE) == "CHANGED"
    assert refused(store.text_for, "careful-review", new.sha256, ONE) == "SKILL_CHANGED"
    assert refused(store.text_for, "careful-review", old.sha256, ONE) == "SKILL_CHANGED"
    store.enable("careful-review", new.sha256, ONE)
    assert store.text_for("careful-review", new.sha256, ONE)


def test_a_changed_copy_is_not_used(tmp_path: Path) -> None:
    store = SkillStore(tmp_path / "x")
    entry = store.add(write(tmp_path / "s.md", TEXT))
    store.enable("careful-review", entry.sha256, ONE)
    write(tmp_path / "x" / "skills" / f"{entry.sha256}.md", TEXT.replace("whole", "wrong"))
    assert refused(store.text_for, "careful-review", entry.sha256, ONE) == "SKILL_TEXT_CHANGED"


INVISIBLE = ["\u034f", "\u115f", "\u1160", "\u17b4", "\u17b5", "\u180b", "\u180f", "\u2800", "\u3164", "\ufe00", "\ufe0f",
             "\uffa0", "\U000e0100", "\U000e01ef"]


@pytest.mark.parametrize("character", INVISIBLE, ids=[f"{ord(item):x}" for item in INVISIBLE])
def test_letters_that_draw_nothing_are_refused_and_never_shown_raw(character: str) -> None:
    assert refused(parse_skill, TEXT.replace("whole", "whole" + character).encode()) == "SKILL_HAS_HIDDEN_CHARACTERS"
    shown = printable_text(f"a{character}b")
    assert character not in shown and f"{ord(character):x}" in shown
