# SPDX-License-Identifier: AGPL-3.0-only
"""Where a name at a place in a file is defined, and where it is used."""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from itertools import islice
from pathlib import Path
from typing import Any

from pados.packs.files.python_outline import places as typed_places
from pados.packs.language_servers import words as say
from pados.packs.language_servers.answer import Outside, Place, clean
from pados.packs.language_servers.project import Project, SourceFile, read_project
from pados.packs.language_servers.servers import SERVERS
from pados.packs.language_servers.session import Allowed, Asked, allowed_of, ask
from pados.work_kinds.contract import Outcome, ToolInput, ToolRefused, ToolResult
from pados.work_kinds.writing import csv_file, json_file, plain

OPEN_MAX, MENTIONS_MAX, TEXT_MAX = 500, 2000, 160
PLACES_MAX = 50_000  # with the text of the name, held at a time: a hostile project could be made of nothing else
_WHOLE = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class Target:
    path: str
    line: int  # from 1
    column: int  # from 1, in characters
    name: str


@dataclass(frozen=True)
class Found:
    definitions: tuple[Place, ...]
    uses: tuple[Place, ...]
    outside: tuple[Outside, ...]  # of the definition
    mentions: tuple[Place, ...]
    mentions_cut: bool
    unusable: int


def _whole(value: object) -> int:
    text = str(value or "")
    if text and not _WHOLE.fullmatch(text):
        raise ToolRefused("CODE_PLACE_NOT_A_WHOLE_NUMBER", text[:20])
    return int(text or 0)


def _file(values: Mapping[str, Any]) -> str:
    found = typed_places(str(values.get("file") or ""))
    if len(found) != 1 or found[0] == ".":
        raise ToolRefused("PROJECT_PATH_INVALID", str(values.get("file") or "")[:80])
    return found[0]


def name_pattern(name: str) -> re.Pattern[str]:
    """The name as a whole word. ``$`` belongs to names of JavaScript."""
    return re.compile(rf"(?<![\w$]){re.escape(name)}(?![\w$])")


def check(values: Mapping[str, Any]) -> None:
    """Before anything is stored: the shape of the place, and whether the server reads such a file."""
    path, name = _file(values), str(values.get("name") or "")
    _whole(values.get("line")), _whole(values.get("column"))
    if len(name.split()) != 1 or name != name.strip():
        raise ToolRefused("CODE_NAME_IS_NOT_ONE_WORD", name[:80])
    server = SERVERS.get(str(values.get("server")))
    if server is not None and Path(path).suffix.lower() not in server.languages:
        raise ToolRefused("LANGUAGE_SERVER_READS_OTHER_FILES", ", ".join(server.languages))


def target_of(values: Mapping[str, Any], project: Project) -> Target:
    path, name = _file(values), str(values["name"])
    source = project.files.get(path)
    if source is None:
        why = dict(project.left_out).get(path)
        raise ToolRefused("CODE_FILE_LEFT_OUT" if why else "PROJECT_PATH_NOT_FOUND", path)
    line, column = _whole(values["line"]), _whole(values.get("column"))
    if not 1 <= line <= len(source.lines):
        raise ToolRefused("CODE_LINE_NOT_IN_THE_FILE", str(len(source.lines)))
    columns = [found.start() + 1 for found in name_pattern(name).finditer(source.lines[line - 1])]
    if column:
        columns = [start for start in columns if start <= column < start + len(name)]
    if not columns:
        raise ToolRefused("CODE_NAME_NOT_THERE", f"{path}:{line}")
    if len(columns) > 1:
        raise ToolRefused("CODE_NAME_SEVERAL_TIMES", ", ".join(map(str, columns[:20])))
    return Target(path, line, columns[0], name)


def _in_file(path: str, source: SourceFile, pattern: re.Pattern[str]) -> Iterator[Place]:
    for row, line in enumerate(source.lines, start=1):
        for found in pattern.finditer(line):
            yield Place(path, row, found.start() + 1, row, found.end() + 1)


def mentions(project: Project, name: str) -> tuple[list[Place], list[str]]:
    """The first places with the text of the name, whatever it means there, and every file that has one."""
    pattern = name_pattern(name)
    places: list[Place] = []
    files: list[str] = []
    for path, source in sorted(project.files.items()):
        if name.encode("utf-8", "replace") in source.data:
            found = list(islice(_in_file(path, source, pattern), max(1, PLACES_MAX + 1 - len(places))))
            files += [path] if found else []
            places += found[:PLACES_MAX + 1 - len(places)]
    return places, files


def _question(target: Target, project: Project, others: Sequence[str]) -> dict[str, Any]:
    """The server opens every file that holds the name, so it can not have missed one while it still reads the project."""
    before = project.files[target.path].lines[target.line - 1][:target.column - 1]
    return {"places": {"file": target.path, "line": target.line - 1, "before": before, "open": others[:OPEN_MAX]}}


def _found(asked: Asked, named: Sequence[Place]) -> Found:
    defined, outside, bad = asked.reader.places(asked.answer.definition)
    used, _, bad_uses = asked.reader.places(asked.answer.references)
    known = {(place.path, place.line, place.column) for place in (*defined, *used)}
    starts = {(place.path, place.line, place.column) for place in defined}
    rest = [place for place in named if (place.path, place.line, place.column) not in known]
    return Found(tuple(defined), tuple(place for place in used if (place.path, place.line, place.column) not in starts), tuple(outside),
                 tuple(rest[:MENTIONS_MAX]), len(rest) > MENTIONS_MAX or len(named) > PLACES_MAX, asked.answer.unusable + bad + bad_uses)


def _row(project: Project, place: Place) -> tuple[object, ...]:
    return clean(place.path, 400), place.line, place.column, clean(project.files[place.path].lines[place.line - 1][:4 * TEXT_MAX].strip(), TEXT_MAX)


def _outside_name(found: Outside, words: dict[str, str]) -> str:
    return f"{words['library']}: {found.name}" if found.name else words["elsewhere"]


def _table(project: Project, places: Sequence[Place], words: dict[str, str]) -> list[str]:
    return say.shown([_row(project, place) for place in places], [words[key] for key in ("file", "line", "column", "text")], words)


def _report(given: ToolInput, allowed: Allowed, project: Project, target: Target, asked: Asked, found: Found, unfinished: list[tuple[str, int]]) -> bytes:
    language = str(given.values["language"])
    words = say.WORDS[language]
    lines = [*say.head(given.title, allowed, project, words),
             f"- {words['asked']}: {plain(target.name)} ({plain(clean(target.path, 400))}:{target.line}:{target.column})", "",
             *say.unfinished_part(unfinished, asked, words, language), f"## {words['defined']}", ""]
    if found.definitions:
        lines += _table(project, found.definitions, words)
    if found.outside:
        lines += [f"{words['outside']}. {words['outside_help']}", "",
                  *say.shown([(_outside_name(item, words), item.line) for item in found.outside], (words["file"], words["line"]), words)]
    if not found.definitions and not found.outside:
        lines += [words["no_definition"], ""]
    lines += [f"## {words['used']} ({len(found.uses)})", "", *(_table(project, found.uses, words) if found.uses else [words["no_use"], ""])]
    if found.mentions:
        count = f"{len(found.mentions)}{'+' if found.mentions_cut else ''}"
        lines += [f"## {words['mentions']} ({count})", "", words["mentions_help"], "", *_table(project, found.mentions, words)]
    paths = [target.path, *(place.path for place in (*found.definitions, *found.uses))]
    return "\n".join([*lines, *say.tail(allowed, project, project.left_out, paths, words, language)]).encode("utf-8")


def _csv(project: Project, found: Found) -> bytes:
    rows: list[Sequence[object]] = [("what", "file", "line", "column", "text", "end_line", "end_column", "file_sha256")]
    for what, places in (("definition", found.definitions), ("use", found.uses), ("same text only", found.mentions)):
        rows += [(what, *_row(project, place), place.end_line, place.end_column, project.files[place.path].sha256) for place in places]
    rows += [("definition outside of the project", item.name, item.line, "", "", "", "", "") for item in found.outside]
    return csv_file(rows)


def find_name(given: ToolInput) -> ToolResult:
    allowed = allowed_of(given.values.get("server"))
    root = Path.cwd()
    project = read_project(root, allowed.server.languages)
    target = target_of(given.values, project)
    named, holding = mentions(project, target.name)
    others = [path for path in holding if path != target.path]
    asked = ask(root, allowed, project, _question(target, project, others))
    if asked.answer.state == "NOT_SUPPORTED":
        raise ToolRefused("LANGUAGE_SERVER_CANNOT_DO_THIS", allowed.server.label)
    found = _found(asked, named)
    unfinished = say.unfinished_of(asked, len(project.left_out), found.unusable)
    if not (found.definitions or found.outside or found.uses) and asked.answer.state != "DONE":
        raise ToolRefused("LANGUAGE_SERVER_GAVE_NO_ANSWER", asked.answer.state)
    if not found.definitions and not found.outside:
        unfinished.append(("NO_DEFINITION", 1))
    if len(others) > OPEN_MAX:
        unfinished.append(("NOT_OPENED", len(others) - OPEN_MAX))
    record = {**say.record(allowed, project, asked, unfinished, project.left_out), "asked": asdict(target),
              "definitions": [asdict(item) for item in found.definitions], "definitions_outside": [asdict(item) for item in found.outside],
              "uses": [asdict(item) for item in found.uses], "same_text_only": [asdict(item) for item in found.mentions], "same_text_only_cut": found.mentions_cut}
    return ToolResult(Outcome.PARTIAL if unfinished else Outcome.COMPLETE,
                      {"name-places.md": _report(given, allowed, project, target, asked, found, unfinished), "name-places.csv": _csv(project, found),
                       "result.json": json_file(record)},
                      {**say.facts(allowed, project, unfinished), "definitions": len(found.definitions) + len(found.outside), "uses": len(found.uses)})
