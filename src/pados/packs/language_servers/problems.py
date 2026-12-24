# SPDX-License-Identifier: AGPL-3.0-only
"""Which problems a language server reports for files of the project."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from pados.packs.files.python_outline import places as typed_places
from pados.packs.language_servers import words as say
from pados.packs.language_servers.answer import Place, clean
from pados.packs.language_servers.project import Project, read_project
from pados.packs.language_servers.session import Allowed, Asked, allowed_of, ask
from pados.work_kinds.contract import Outcome, ToolInput, ToolRefused, ToolResult
from pados.work_kinds.writing import csv_file, json_file

SEVERITIES = {1: "ERROR", 2: "WARNING", 3: "INFORMATION", 4: "HINT"}
MESSAGE_MAX = 1000


@dataclass(frozen=True)
class Problem:
    place: Place
    severity: str
    rule: str
    message: str
    doubtful: bool  # the file needs a package that PADOS does not copy, so the server knows less than it should


def check(values: Mapping[str, Any]) -> None:
    typed_places(str(values.get("paths") or ""))


def chosen(project: Project, raw: str) -> tuple[list[str], list[tuple[str, str]]]:
    """The files to check, and those of the chosen places that could not be used. Every chosen place must name something."""
    files: dict[str, None] = {}
    left: dict[tuple[str, str], None] = {}
    for place in typed_places(raw):
        def below(path: str, folder: str = place) -> bool:
            return folder == "." or path == folder or path.startswith(f"{folder}/")
        named = [path for path in sorted(project.files) if below(path)]
        # A folder above that can not be read hides the chosen place as well.
        unusable = [item for item in project.left_out if below(item[0]) or place.startswith(f"{item[0]}/")]
        if not named and not unusable:
            raise ToolRefused("CODE_FILES_NOT_FOUND_IN", place)
        files.update(dict.fromkeys(named))
        left.update(dict.fromkeys(unusable))
    return list(files), list(left)


def _problems(asked: Asked, allowed: Allowed, wanted: Sequence[str]) -> tuple[list[Problem], list[str], int]:
    """The problems, the files the server answered for, and how many problems name no real place."""
    found, answered, bad = [], [], asked.answer.unusable
    for path in wanted:
        if path not in asked.answer.problems:
            continue
        answered.append(path)
        doubtful = any(item[5] in allowed.server.not_found for item in asked.answer.problems[path])
        for line, start, end_line, end, severity, rule, message in asked.answer.problems[path]:
            place = asked.reader.range_of(path, (line, start, end_line, end))
            if place is None:
                bad += 1
                continue
            found.append(Problem(place, SEVERITIES[severity], clean(rule, 100), clean(message, MESSAGE_MAX, asked.hidden), doubtful))
    order = {name: number for number, name in SEVERITIES.items()}
    return sorted(found, key=lambda item: (item.doubtful, item.place.path, order[item.severity], item.place, item.rule, item.message)), answered, bad


def _report(given: ToolInput, allowed: Allowed, project: Project, asked: Asked, found: Sequence[Problem], answered: Sequence[str],
            left_out: Sequence[tuple[str, str]], unfinished: list[tuple[str, int]]) -> bytes:
    language = str(given.values["language"])
    words = say.WORDS[language]
    counts = Counter(item.severity for item in found)
    sure, doubtful = [item for item in found if not item.doubtful], [item for item in found if item.doubtful]
    lines = [*say.head(given.title, allowed, project, words), f"- {words['checked']}: {len(answered)}", f"- {words['problems']}: {len(found)}"
             + "".join(f", {words[name]} {counts[name]}" for name in SEVERITIES.values() if counts[name]), "",
             *say.unfinished_part(unfinished, asked, words, language), f"## {words['problems']} ({len(sure)})", ""]
    lines += _table(sure, words) if sure else [words["no_sure_problem" if doubtful else "no_problem"], ""]
    if doubtful:
        lines += [f"## {words['doubtful']} ({len(doubtful)})", "", words["doubtful_help"], "", *_table(doubtful, words)]
    return "\n".join([*lines, *say.tail(allowed, project, left_out, (item.place.path for item in found), words, language)]).encode("utf-8")


def _table(found: Sequence[Problem], words: dict[str, str]) -> list[str]:
    return say.shown([(clean(item.place.path, 400), item.place.line, item.place.column, words[item.severity], item.rule, item.message) for item in found],
                     [words[key] for key in ("file", "line", "column", "kind", "rule", "message")], words)


def _csv(project: Project, found: Sequence[Problem]) -> bytes:
    return csv_file([("file", "line", "column", "end_line", "end_column", "kind", "rule", "message", "package_missing_in_file", "file_sha256"),
                     *((clean(item.place.path, 400), item.place.line, item.place.column, item.place.end_line, item.place.end_column, item.severity.lower(),
                        item.rule, item.message, "yes" if item.doubtful else "no", project.files[item.place.path].sha256) for item in found)])


def find_problems(given: ToolInput) -> ToolResult:
    allowed = allowed_of(given.values.get("server"))
    root = Path.cwd()
    project = read_project(root, allowed.server.languages)
    wanted, left_out = chosen(project, str(given.values.get("paths") or ""))
    if not wanted:
        raise ToolRefused("CODE_FILE_LEFT_OUT", left_out[0][0])
    asked = ask(root, allowed, project, {"problems": {"files": wanted}})
    if asked.answer.state == "NOT_SUPPORTED":
        raise ToolRefused("LANGUAGE_SERVER_CANNOT_DO_THIS", allowed.server.label)
    found, answered, bad = _problems(asked, allowed, wanted)
    if not answered:
        raise ToolRefused("LANGUAGE_SERVER_GAVE_NO_ANSWER", asked.answer.state)
    # A file that is only needed by a checked one counts too: without it the messages can be wrong.
    left_out = [*dict.fromkeys((*left_out, *project.left_out)), *((path, "NOT_ANSWERED") for path in wanted if path not in asked.answer.problems)]
    unfinished = say.unfinished_of(asked, len(left_out), bad)
    counts = Counter(item.severity.lower() for item in found)
    record = {**say.record(allowed, project, asked, unfinished, left_out), "checked": answered,
              "problems": [{**asdict(item), "place": asdict(item.place)} for item in found]}
    return ToolResult(Outcome.PARTIAL if unfinished else Outcome.COMPLETE,
                      {"problems.md": _report(given, allowed, project, asked, found, answered, left_out, unfinished), "problems.csv": _csv(project, found),
                       "result.json": json_file(record)},
                      {**say.facts(allowed, project, unfinished), "files_checked": len(answered), "problems": dict(counts), "problems_in_files_without_their_packages": sum(item.doubtful for item in found)})
