# SPDX-License-Identifier: AGPL-3.0-only
"""The acceptance of the setup takes long, so a command that PADOS no longer has must be found before it starts."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import click
import pytest
import typer.main

from pados.cli.main import app

ACCEPTANCE = Path(__file__).resolve().parents[2] / "packages" / "installer" / "acceptance"


def _words(call: ast.Call) -> list[str]:
    """The words that are written in the call for ``pados``: ``run.pados("key", "list")`` or a list that starts with pados.cmd."""
    given: list[ast.expr] = []
    if isinstance(call.func, ast.Attribute) and call.func.attr == "pados":
        given = call.args
    elif call.args and isinstance(call.args[0], ast.List) and "pados.cmd" in ast.unparse(call.args[0].elts[0]):
        given = call.args[0].elts[1:]
    words = []
    for one in given:
        if not (isinstance(one, ast.Constant) and isinstance(one.value, str)) or one.value.startswith("-"):
            break
        words.append(one.value)
    return words


def _used() -> set[tuple[str, ...]]:
    calls = [node for path in ACCEPTANCE.glob("*.py") for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
             if isinstance(node, ast.Call)]
    return {tuple(words) for call in calls if (words := _words(call))}


def _exists(words: tuple[str, ...]) -> bool:
    command: click.Command = typer.main.get_command(app)
    for word in words:
        inner = getattr(command, "commands", None)  # a command without commands of its own takes the rest as arguments
        if inner is None:
            return True
        if word not in inner:
            return False
        command = inner[word]
    return not getattr(command, "commands", None)


def _of_the_launcher() -> set[str]:
    """The commands that the start program in Node answers itself (``pados up``)."""
    source = (ACCEPTANCE.parents[1] / "cli" / "lib" / "main.js").read_text(encoding="utf-8")
    return set(re.findall(r"^  (\w+): \{ spec: .*\brun: ", source, re.MULTILINE))


@pytest.mark.parametrize("words", sorted(_used()), ids=" ".join)
def test_every_command_of_the_acceptance_exists(words: tuple[str, ...]) -> None:
    assert _exists(words) or (len(words) == 1 and words[0] in _of_the_launcher()), f"pados {' '.join(words)}"


def test_the_commands_are_found_and_a_wrong_one_is_noticed() -> None:
    assert {("key", "list"), ("remote", "status"), ("up",), ("down",)} <= _used()
    assert not _exists(("secret", "list")) and not _exists(("secret",)) and _exists(("key", "list"))


@pytest.mark.parametrize("group", ["secret", "key", "remote"])
def test_the_help_of_the_start_program_names_only_commands_that_exist(group: str) -> None:
    source = (ACCEPTANCE.parents[1] / "cli" / "lib" / "main.js").read_text(encoding="utf-8")
    line = re.search(rf"^  {group}  .*: ?(.*)$", source, re.MULTILINE)
    assert line is not None
    listed = [word for part in re.findall(r"(?:^|[ :])((?:[a-z-]+, )+[a-z-]+)", line.group(0)) for word in part.split(", ")]
    assert listed and all(_exists((group, word)) for word in listed), listed


def test_the_evidence_says_what_the_folders_are_like_and_not_their_names() -> None:
    from tests.release_supply_chain.windows_program import module

    about = module("about_run")
    assert about.folder(Path("C:/a b/驗收 ไทย 한글")) == {"characters": len("C:/a b/驗收 ไทย 한글"),
                                                       "letters": ["CJK", "HANGUL", "LATIN", "THAI", "blank"]}
    assert about.folder(Path("C:/ab"))["letters"] == ["LATIN"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", about.began())
