# SPDX-License-Identifier: AGPL-3.0-only
"""Two versions of a drawing side by side: everything that the report of one drawing says, except shapes and handles.

Every section names the fields that it compares, and what is not compared is a list of its own (``NOT_COMPARED``). A field
that is new in the record of a drawing belongs in one of the two; tests/packs/drawings/test_compare_fields.py checks that.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from pados.packs.drawings.compare_words import TEXT
from pados.packs.drawings.record import Read, data_file, drawing, parts, spots
from pados.packs.drawings.report import (
    ROWS,
    Words,
    attributes,
    block_row,
    file_facts,
    measured,
    not_read,
    notice,
    notices,
    place,
    quantity,
    states,
)
from pados.packs.drawings.texts import cut, visible
from pados.packs.drawings.words import WORDS
from pados.work_kinds.contract import (
    OUTPUT_MAX_BYTES,
    Outcome,
    ToolInput,
    ToolRefused,
    ToolResult,
)
from pados.work_kinds.writing import csv_file, markdown_table, plain

NOT_COMPARED = ("SHAPES", "HANDLES", "PREVIEW", "DIGITS", "LETTERS", "CONTENT")
SHOWN, AROUND = 240, 60  # characters of a long text in the table, and how many of them are before the first difference
Change = tuple[str, str, str, str, str]  # ADDED, REMOVED or CHANGED; what; where; before; after
Facts = Mapping[str, Any]
Named = dict[str, tuple[str, str]]  # what it is compared by -> (name, everything that is said about it)


class Line(tuple[str, str, str, str]):
    """Handle, what it is, where it is, what it says."""

    __slots__ = ()


def _named(before: Named, after: Named) -> list[Change]:
    found: list[Change] = []
    for key in dict.fromkeys([*before, *after]):
        old, new = before.get(key), after.get(key)
        if old is None and new is not None:
            found.append(("ADDED", new[0], "", "", new[1]))
        elif new is None and old is not None:
            found.append(("REMOVED", old[0], "", old[1], ""))
        elif old is not None and new is not None and old[1] != new[1]:
            found.append(("CHANGED", new[0], "", old[1], new[1]))
    return found


# --- rows with a handle -----------------------------------------------------------------------------------------------
Key = Callable[[Line], tuple[str, ...] | None]


def _pairs(before: list[Line], after: list[Line], key: Key) -> tuple[list[tuple[Line, Line]], list[Line], list[Line]]:
    """Rows of the two versions with the same key, and what is left of each version."""
    waiting: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for at in range(len(after) - 1, -1, -1):
        name = key(after[at])
        if name is not None:
            waiting[name].append(at)
    found, left, used = [], [], set()
    for row in before:
        name = key(row)
        if name is not None and waiting.get(name):
            at = waiting[name].pop()
            used.add(at)
            found.append((row, after[at]))
        else:
            left.append(row)
    return found, left, [row for at, row in enumerate(after) if at not in used]


def _same_object(row: Line) -> tuple[str, ...] | None:
    return (row[0], row[1]) if row[0] else None


def _keeps_handles(before: Sequence[Line], after: Sequence[Line]) -> bool:
    """Most rows whose handle is in both versions say the same in both: the program did not give new handles."""
    old, new = ({row[0]: row for row in rows if row[0]} for rows in (before, after))
    common = old.keys() & new.keys()
    return 2 * sum(1 for handle in common if old[handle] == new[handle]) >= len(common)


def _rows(before: list[Line], after: list[Line], kept: bool) -> tuple[list[Change], int]:
    """The changes, and how many rows say the same under another handle. When the handles were kept they decide first which
    two rows belong together, so that two values that changed places are two changes."""
    _, before, after = _pairs(before, after, tuple)
    if kept:
        changed, before, after = _pairs(before, after, _same_object)
        same, before, after = _pairs(before, after, lambda row: row[1:])
    else:
        same, before, after = _pairs(before, after, lambda row: row[1:])
        changed, before, after = _pairs(before, after, _same_object)

    def where(row: Line, other: Line | None = None) -> str:
        spot = row[2] if other is None or other[2] == row[2] else f"{row[2]} → {other[2]}"
        return f"{spot}, {row[0]}" if row[0] else spot

    return [*(("CHANGED", old[1], where(old, new), old[3], new[3]) for old, new in changed),
            *(("REMOVED", row[1], where(row), row[3], "") for row in before),
            *(("ADDED", row[1], where(row), "", row[3]) for row in after)], len(same)


def _texts(read: Read, words: Words) -> list[Line]:
    return [Line((handle, f"{kind} {tag}".strip(), f"{place(words, where)}, {layer}", text + (f" [{words['hidden_attribute']}]" if hidden else "")))
            for handle, layer, kind, where, tag, text, hidden in read.texts]


def _sizes(read: Read, words: Words) -> list[Line]:
    found = []
    for row in read.facts["dimensions"]:
        said = measured(words, row) + (f" [{words['blank'] if row[6] == ' ' else row[6]}]" if row[6] else "")
        said += "".join(f", {name}: {text}" for name, text in ((words["dimension_head"][3], row[10]), (words["dimension_head"][4], row[7])) if text)
        found.append(Line((row[0], str(words["kinds"][row[3]]), f"{place(words, row[2])}, {row[1]}", said)))
    return found


# --- things with a name -----------------------------------------------------------------------------------------------
def _counts(item: Facts) -> str:
    return f"{item['model']} / {item['paper']} / {item['blocks']}"


def _layers(facts: Facts, words: Words) -> Named:
    return {layer["name"].upper(): (layer["name"], "; ".join([_counts(layer), *states(words, layer)])) for layer in facts["layers"]}


def _blocks(facts: Facts, words: Words) -> Named:
    rows = {block["name"].upper(): block_row(words, block) for block in facts["blocks"]}
    return {key: (row[0], " / ".join(cell for cell in row[1:] if cell)) for key, row in rows.items()}


def _parts(facts: Facts, words: Words) -> Named:
    found = {}
    for part in parts(facts):
        number, name = part.numbers, f"{part.block}: {attributes(words, part)}" if part.attributes else part.block
        said = [quantity(words, number["model"], number["model_hidden"]), quantity(words, number["paper"], number["paper_hidden"]), str(part.references),
                spots(part.places, lambda item: place(words, item), always=True), spots(part.layers, always=True)]
        found[repr((part.block.upper(), part.attributes, part.hidden_attributes))] = name, " / ".join(said)
    return found


def _hidden(facts: Facts, words: Words) -> Named:
    return {f"{item['type']} {item['block'].upper()}": (f"{item['type']} {item['block']}".strip(), " / ".join([
        str(item["count"]), spots(dict(item["layers"]), always=True), ", ".join(place(words, where) for where in item["places"])])) for item in facts["hidden"]}


def _unread(facts: Facts, words: Words) -> Named:
    return {item["type"]: (item["type"], " / ".join([str(item["count"]), ", ".join(item["layers"]), words["why"][item["why"]]])) for item in facts["not_read"]}


def _notices(facts: Facts, words: Words) -> Named:
    """The whole sentence, with every name: the shortened list of the report could hide a difference."""
    return {key: (key, notice(words, key, value if not isinstance(value, list) else ", ".join(value)))
            for key, value in facts["notices"].items() if key != "COORDINATES_NOT_USABLE_AT"}


def _changes(before: Read, after: Read, language: str) -> tuple[dict[str, list[Change]], dict[str, int]]:
    words = WORDS[language]
    rows = {name: (make(before, words), make(after, words)) for name, make in (("texts", _texts), ("dimensions", _sizes))}
    kept = _keeps_handles([line for old, _ in rows.values() for line in old], [line for _, new in rows.values() for line in new])
    handled = {name: _rows(old, new, kept) for name, (old, new) in rows.items()}

    def named(make: Callable[[Facts, Words], Named]) -> list[Change]:
        return _named(make(before.facts, words), make(after.facts, words))

    return {"file": named(lambda facts, words: file_facts(words, facts)), "layers": named(_layers), "texts": handled["texts"][0],
            "dimensions": handled["dimensions"][0], "blocks": named(_blocks), "parts": named(_parts),
            "types": named(lambda facts, _: {item["type"]: (item["type"], _counts(item)) for item in facts["entities"]}),
            "hidden": named(_hidden), "not_read": named(_unread), "notices": named(_notices)}, {name: same for name, (_, same) in handled.items()}


# --- the report -------------------------------------------------------------------------------------------------------
def difference(old: str, new: str) -> tuple[str, str]:
    """The part of two long texts where they differ, and blanks as signs when only those differ."""
    if old and new and " ".join(old.split()) == " ".join(new.split()):
        old, new = (text.replace(" ", "␣").replace("\n", "⏎") for text in (old, new))
    if max(len(old), len(new)) <= SHOWN or not old or not new:
        return cut(old, SHOWN), cut(new, SHOWN)
    same = next((at for at, (one, other) in enumerate(zip(old, new, strict=False)) if one != other), min(len(old), len(new)))
    start = max(0, same - AROUND)

    def part(text: str) -> str:
        return ("…" if start else "") + text[start:start + SHOWN] + ("…" if len(text) > start + SHOWN else "")

    return part(old), part(new)


def _tally(changes: Sequence[Change]) -> dict[str, int]:
    return {kind: sum(1 for change in changes if change[0] == kind) for kind in ("ADDED", "REMOVED", "CHANGED")}


def _section(part: str, found: Sequence[Change], other_handles: int, own: Words, words: Words) -> list[str]:
    heads = {"layers": words["layer_head"][1:4], "types": words["entity_head"][1:4], "blocks": words["block_head"][1:5]}
    lines = [f"## {own['parts'][part]}", "", own["compared"].format(fields=own["fields"][part]), ""]
    lines += [" / ".join(heads[part]), ""] if part in heads and found else [own["line_parts"], ""] if part == "parts" and found else []
    rows = [(own["changes"][kind], cut(what, SHOWN), where, *difference(old, new)) for kind, what, where, old, new in found[:ROWS]]
    lines += markdown_table(own["head"], rows) if rows else [own["nothing"], ""]
    lines += [own["more"].format(n=len(found) - ROWS), ""] if len(found) > ROWS else []
    return [*lines, *([own["other_handles"].format(n=other_handles), ""] if other_handles else [])]


def _markdown(title: str, sides: Mapping[str, Read], changes: Mapping[str, list[Change]], other_handles: Mapping[str, int], language: str) -> str:
    own, words = TEXT[language], WORDS[language]
    lines = [f"# {own['title']}: {plain(visible(title))}", ""]
    for side, read in sides.items():
        item = read.document
        lines += [own["source"].format(side=own[side], title=plain(item.title), file=plain(item.file_name), version=item.version, sha=item.sha256), ""]
    lines += [own["same_file"], ""] if sides["before"].document.sha256 == sides["after"].document.sha256 else []
    lines += [own["method"], "", f"## {own['summary']}", "",
              *markdown_table(own["summary_head"], [(own["parts"][part], *_tally(found).values()) for part, found in changes.items()])]
    lines += [f"## {own['not_compared_title']}", "", *(f"- {own['not_compared'][code]}" for code in NOT_COMPARED), ""]
    for part, found in changes.items():
        lines += _section(part, found, other_handles.get(part, 0), own, words)
    lines += [f"## {own['blind']}", ""]
    for side, read in sides.items():
        lines += [f"### {own[side]}", "", *(line.replace("## ", "#### ", 1) if line.startswith("## ") else line
                                          for line in (*notices(words, read.facts), *not_read(words, read.facts)))]
    return "\n".join(lines)


def drawing_compare(given: ToolInput) -> ToolResult:
    language = str(given.values.get("language") or "zh")
    sides = {name: drawing(given, name) for name in ("before", "after")}
    changes, other_handles = _changes(sides["before"], sides["after"], language)
    tally = {part: _tally(found) for part, found in changes.items()}
    before, after = sides["before"].document.sha256, sides["after"].document.sha256
    rows = [("part", "change", "item", "place", "before", "after", "before_sha256", "after_sha256"),
            *((part, *change, before, after) for part, found in changes.items() for change in found)]
    record = {"schema": "pados.drawing-comparison.v2", **{name: read.source for name, read in sides.items()}, "summary": tally,
              "changes": changes, "compared": TEXT["en"]["fields"], "not_compared": {code: TEXT["en"]["not_compared"][code] for code in NOT_COMPARED},
              "same_under_another_handle": other_handles, "not_read": {name: read.facts["not_read"] for name, read in sides.items()},
              "notices": {name: read.facts["notices"] for name, read in sides.items()}, "shapes_compared": False}
    files = {"comparison.md": _markdown(given.title, sides, changes, other_handles, language).encode("utf-8"), "changes.csv": csv_file(rows),
             "result.json": data_file(record)}
    if sum(map(len, files.values())) > OUTPUT_MAX_BYTES:
        raise ToolRefused("OUTPUT_TOO_LARGE")
    partial = any(read.incomplete for read in sides.values())
    return ToolResult(Outcome.PARTIAL if partial else Outcome.COMPLETE, files, {
        "before_sha256": before, "after_sha256": after, **{part: sum(found.values()) for part, found in tally.items()},
        "same_under_another_handle": sum(other_handles.values()), "not_compared": list(NOT_COMPARED), "shapes_compared": False})
