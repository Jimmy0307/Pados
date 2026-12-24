# SPDX-License-Identifier: AGPL-3.0-only
"""The report of one drawing: Markdown for people, CSV for a spreadsheet, JSON with everything, and the preview."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pados.packs.drawings.picture import svg
from pados.packs.drawings.record import Part, Read, data_file, drawing, parts, shown
from pados.packs.drawings.words import UNITS, WORDS
from pados.work_kinds.contract import (
    OUTPUT_MAX_BYTES,
    Outcome,
    ToolInput,
    ToolRefused,
    ToolResult,
)
from pados.work_kinds.writing import csv_file, markdown_table, plain

ROWS, TAGS, MANY = 200, 60, 10**12
Words = Mapping[str, Any]


def place(words: Words, stored: str) -> str:
    kind, _, name = stored.partition(" ")
    return str(words["place"][kind]).format(name=name)


def count(words: Words, value: int | None) -> str:
    return str(words["no_count"]) if value is None else str(words["many"]) if value >= MANY else str(value)


def unit(words: Words, code: int | None) -> str:
    if code is None or code == 0:
        return str(words["unit_none" if code is None else "unit_less"])
    return UNITS[code][words is WORDS["en"]] if code in UNITS else str(words["unit_unknown"]).format(code=code)


def table(words: Words, head: Sequence[str], rows: Sequence[Sequence[object]], file: str = "result.json") -> list[str]:
    if not rows:
        return [words["nothing"], ""]
    more = [words["more"].format(n=len(rows) - ROWS, file=file), ""] if len(rows) > ROWS else []
    return [*markdown_table(head, rows[:ROWS]), *more]


def version(words: Words, facts: Mapping[str, Any]) -> str:
    form = facts["format"]
    name = f"{form['release']} ({form['version']})" if form["release"] else words["unknown_version"].format(code=form["version"]) \
        if form["version"] else words["no_version"]
    return f"{name}, {words['binary' if form['binary'] else 'ascii']}"


def _size(words: Words, box: Sequence[float] | None, otherwise: str) -> str:
    if box is None:
        return otherwise
    x0, y0, x1, y1 = box
    return str(words["size"]).format(w=shown(x1 - x0), h=shown(y1 - y0), x0=shown(x0), x1=shown(x1), y0=shown(y0), y1=shown(y1))


def _file(words: Words, facts: Mapping[str, Any]) -> list[str]:
    form, units, extents = facts["format"], facts["units"], facts["extents"]
    rows = [(words["version"], version(words, facts)), (words["page"], form["code_page"] or words["none"]),
            (words["read_as"], form["encoding"] or words["only_ascii"]), (words["unit"], unit(words, units["code"]))]
    if units["system"] in (0, 1):
        rows.append((words["system"], f"{words['metric' if units['system'] else 'imperial']} ({words['system_note']})"))
    rows += [(words["stated"], _size(words, extents["stated"], words["none"])),
             (words["calculated"], _size(words, extents["calculated"], words["extents_none"].get(extents["reason"], "")))]
    return [f"## {words['file']}", "", *markdown_table(words["fact"], rows), words["extents_note"], ""]


def notices(words: Words, facts: Mapping[str, Any]) -> list[str]:
    said = [words["notice"][key].format(v=", ".join(map(plain, value)) if isinstance(value, list) else value)
            for key, value in facts["notices"].items() if key in words["notice"]]
    overridden = sum(1 for row in facts["dimensions"] if row[6])
    said += [words["overridden"].format(n=overridden)] if overridden else []
    return [f"## {words['notices']}", "", *(f"- {line}" for line in said), ""] if said else []


def _layers(words: Words, facts: Mapping[str, Any]) -> list[str]:
    rows = []
    for layer in facts["layers"]:
        wrong = {"defined": False, "shown": False, "frozen": True, "locked": True, "plotted": False}
        rows.append((layer["name"], layer["model"], layer["paper"], layer["blocks"],
                     ", ".join(words["states"][key] for key, value in wrong.items() if layer[key] is value)))
    kinds = [(item["type"], item["model"], item["paper"], item["blocks"]) for item in facts["entities"]]
    return [f"## {words['layers']}", "", *table(words, words["layer_head"], rows),
            f"## {words['entities']}", "", *table(words, words["entity_head"], kinds)]


def _blocks(words: Words, facts: Mapping[str, Any]) -> list[str]:
    rows = []
    for block in facts["blocks"]:
        said = [words["external"].format(path=block["path"] or "?")] if block["external"] else []
        said += [words["undefined"]] if not block["defined"] else []
        said += [words["endless"]] if block["endless"] else []
        said += [words["variants"].format(n=block["variants"])] if block["variants"] else []
        rows.append((block["name"], block["placed"], count(words, block["model"]), count(words, block["paper"]), "; ".join(said)))
    return [f"## {words['blocks']}", "", *([words["block_note"], ""] if rows else []), *table(words, words["block_head"], rows)]


def _attributes(words: Words, found: Sequence[Part]) -> list[str]:
    rows = []
    for part in found:
        if part.attributes:
            more = part.references - len(part.handles[:5])
            handles = " ".join(part.handles[:5]) + (f" {words['and'].format(n=more)}" if more > 0 else "")
            rows.append((part.block, ", ".join(place(words, item) for item in part.places), ", ".join(part.layers), handles,
                         "; ".join(f"{tag} = {text}" for tag, text in part.attributes)))
    return [f"## {words['parts']}", "", *(table(words, words["part_head"], rows, "parts.csv") if rows else [words["parts_none"], ""])]


def _dimensions(words: Words, facts: Mapping[str, Any]) -> list[str]:
    rows = []
    for handle, layer, where, kind, value, origin, override, _, factor in facts["dimensions"]:
        size = f"{shown(value)}{'°' if kind == 'ANGULAR' else ''}{' *' if origin == 'CALCULATED' else ''}" if value is not None else words["missing"]
        size += f" ({words['factor'].format(factor=shown(factor))})" if factor not in (None, 1.0) else ""
        rows.append((words["kinds"][kind], size, words["blank"] if override == " " else override, layer, place(words, where), handle))
    return [f"## {words['dimensions']}", "", *([words["dimension_note"], ""] if rows else []),
            *table(words, words["dimension_head"], rows, "dimensions.csv")]


def not_read(words: Words, facts: Mapping[str, Any]) -> list[str]:
    rows = [(item["type"], item["count"], ", ".join(item["layers"]), words["why"][item["why"]]) for item in facts["not_read"]]
    rows += [(block["name"], block["placed"], "", words["external"].format(path=block["path"] or "?")) for block in facts["blocks"] if block["external"]]
    sections = facts["notices"].get("SECTIONS_NOT_READ")
    return [f"## {words['not_read']}", "", *(table(words, words["not_read_head"], rows) if rows else [words["all_read"], ""]), words["always"], "",
            *([words["sections"].format(names=", ".join(map(plain, sections))), ""] if sections else [])]


def _preview(words: Words, facts: Mapping[str, Any]) -> list[str]:
    made = facts["preview"]
    said = words["preview_none"].get(facts["preview_reason"], "") if made is None else words["preview_file"].format(place=words["places"][made["place"]])
    return [f"## {words['preview']}", "", said, "", *([words["preview_partial"], ""] if made is not None and not made["whole"] else [])]


def _markdown(title: str, read: Read, found: Sequence[Part], language: str) -> str:
    words, facts, item = WORDS[language], read.facts, read.document
    texts = [(place(words, where), layer, kind, handle, f"{tag} = {text}" if tag else text) for handle, layer, kind, where, tag, text in read.texts]
    lines = [f"# {words['title']}: {plain(title)}", "",
             words["source"].format(title=plain(item.title), file=plain(item.file_name), version=item.version, sha=item.sha256), "",
             words["method"], "", *notices(words, facts), *_file(words, facts), *_preview(words, facts), *_layers(words, facts), *_blocks(words, facts),
             *_attributes(words, found), *_dimensions(words, facts), f"## {words['texts']}", "", *table(words, words["text_head"], texts, "texts.csv"),
             *not_read(words, facts)]
    return "\n".join(lines)


def _parts_file(found: Sequence[Part], sha: str) -> bytes:
    """One column for each attribute, up to a limit; the others together in the last one."""
    tags = list(dict.fromkeys(tag for part in found for tag, _ in part.attributes))
    own, rest = tags[:TAGS], set(tags[TAGS:])
    rows: list[Sequence[object]] = [("block", "quantity_model_space", "quantity_paper_space", "references", "places", "layers", "handles",
                                     *(f"attribute {tag}" for tag in own), *(["other_attributes"] if rest else []), "file_sha256")]
    for part in found:
        values: dict[str, str] = {}
        for tag, text in part.attributes:
            values[tag] = f"{values[tag]} / {text}" if tag in values else text
        more = part.references - len(part.handles)
        rows.append((part.block, *("not countable" if number is None else number for number in (part.model, part.paper)), part.references,
                     ", ".join(part.places), ", ".join(part.layers), " ".join(part.handles) + (f" (+{more})" if more > 0 else ""),
                     *(values.get(tag, "") for tag in own),
                     *(["; ".join(f"{tag} = {text}" for tag, text in values.items() if tag in rest)] if rest else []), sha))
    return csv_file(rows)


def drawing_report(given: ToolInput) -> ToolResult:
    read = drawing(given, "drawing")
    facts, sha, found = read.facts, read.document.sha256, parts(read.facts)
    record = {**{key: value for key, value in facts.items() if key not in {"schema", "preview"}}, "schema": "pados.drawing-report.v1",
              "source": read.source, "texts": read.texts,
              "columns": {"texts": ["handle", "layer", "type", "place", "tag", "text"],
                          "dimensions": ["handle", "layer", "place", "type", "measured", "origin", "override", "style", "length_factor"]}}
    files = {
        "report.md": _markdown(given.title, read, found, str(given.values.get("language") or "zh")).encode("utf-8"),
        "parts.csv": _parts_file(found, sha),
        "texts.csv": csv_file([("handle", "layer", "type", "place", "tag", "text", "file_sha256"), *((*row, sha) for row in read.texts)]),
        "dimensions.csv": csv_file([("handle", "layer", "place", "type", "measured", "origin", "overridden_text", "style", "length_factor", "file_sha256"),
                                    *((*row[:4], shown(row[4]), *row[5:8], shown(row[8]), sha) for row in facts["dimensions"])]),
        "result.json": data_file(record)}
    if facts["preview"] is not None:
        files["preview.svg"] = svg(facts["preview"], read.document.title)
    if sum(map(len, files.values())) > OUTPUT_MAX_BYTES:
        raise ToolRefused("OUTPUT_TOO_LARGE")
    return ToolResult(Outcome.PARTIAL if read.incomplete else Outcome.COMPLETE, files, {
        "source_sha256": sha, "layers": len(facts["layers"]), "blocks": len(facts["blocks"]), "texts": len(read.texts),
        "dimensions": len(facts["dimensions"]), "overridden_dimensions": sum(1 for row in facts["dimensions"] if row[6]),
        "types_not_read": len(facts["not_read"]), "notices": sorted(facts["notices"])})
