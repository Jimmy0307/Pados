# SPDX-License-Identifier: AGPL-3.0-only
"""The report of one drawing: Markdown for people, CSV for a spreadsheet, JSON with everything, and the preview."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from pados.packs.drawings.picture import svg
from pados.packs.drawings.record import (
    HANDLES,
    Part,
    Read,
    data_file,
    drawing,
    parts,
    shown,
    spots,
)
from pados.packs.drawings.texts import visible
from pados.packs.drawings.words import UNITS, WORDS
from pados.work_kinds.contract import (
    OUTPUT_MAX_BYTES,
    Outcome,
    ToolInput,
    ToolRefused,
    ToolResult,
)
from pados.work_kinds.writing import csv_file, markdown_table, plain

ROWS, TAGS, NAMES, MANY = 200, 60, 20, 10**12
_ORIGINS = {"OWN": "of this insertion", "CONSTANT": "constant of the block"}
Words = Mapping[str, Any]


def place(words: Words, stored: str) -> str:
    kind, _, name = stored.partition(" ")
    return str(words["place"][kind]).format(name=name)


def count(words: Words, value: int | None) -> str:
    return str(words["no_count"]) if value is None else str(words["many"]) if value >= MANY else str(value)


def quantity(words: Words, total: int | None, hidden: int | None) -> str:
    """The number, and how many of them stand on layers that are off or frozen."""
    return count(words, total) + (f" ({words['on_hidden'].format(n=count(words, hidden))})" if hidden or (hidden is None) != (total is None) else "")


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


def file_facts(words: Words, facts: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """What the report says about the file: key -> (name of the fact, value)."""
    form, units, extents = facts["format"], facts["units"], facts["extents"]
    found = {"version": version(words, facts), "page": form["code_page"] or words["none"],
             "read_as": form["encoding"] or words["only_ascii"], "unit": unit(words, units["code"])}
    if units["system"] is not None:
        system = words["metric" if units["system"] else "imperial"] if units["system"] in (0, 1) else words["unit_unknown"].format(code=units["system"])
        found["system"] = f"{system} ({words['system_note']})"
    found["stated"] = _size(words, extents["stated"], words["none"])
    found["calculated"] = _size(words, extents["calculated"], words["extents_none"].get(extents["reason"], ""))
    return {key: (words[key], str(value)) for key, value in found.items()}


def _file(words: Words, facts: Mapping[str, Any]) -> list[str]:
    return [f"## {words['file']}", "", *markdown_table(words["fact"], list(file_facts(words, facts).values())), words["extents_note"], ""]


def names(words: Words, found: Sequence[object]) -> str:
    more = [words["and"].format(n=len(found) - NAMES)] if len(found) > NAMES else []
    return ", ".join([*map(plain, found[:NAMES]), *more])


def notice(words: Words, key: str, value: Any) -> str:
    sentence = words["sections"] if key == "SECTIONS_NOT_READ" else words["notice"][key]
    return str(sentence.format(v=names(words, value) if isinstance(value, list) else value))


def notices(words: Words, facts: Mapping[str, Any]) -> list[str]:
    said = [notice(words, key, value) for key, value in facts["notices"].items() if key != "SECTIONS_NOT_READ"]
    overridden = sum(1 for row in facts["dimensions"] if row[6])
    said += [words["overridden"].format(n=overridden)] if overridden else []
    return [f"## {words['notices']}", "", *(f"- {line}" for line in said), ""] if said else []


def states(words: Words, layer: Mapping[str, Any]) -> list[str]:
    wrong = {"defined": False, "shown": False, "frozen": True, "frozen_new": True, "locked": True, "plotted": False}
    return [words["states"][key] for key, value in wrong.items() if layer[key] is value]


def _off(facts: Mapping[str, Any], off: str, frozen: str) -> dict[str, str]:
    """Layers that are not shown: name -> what to say about it."""
    return {layer["name"]: " ".join([*([] if layer["shown"] else [off]), *([frozen] if layer["frozen"] else [])])
            for layer in facts["layers"] if layer["frozen"] or not layer["shown"]}


def _marked(words: Words, facts: Mapping[str, Any]) -> Callable[[str], str]:
    off = _off(facts, words["states"]["shown"], words["states"]["frozen"])
    return lambda layer: f"{layer} ({off[layer]})" if layer in off else layer


def _layers(words: Words, facts: Mapping[str, Any]) -> list[str]:
    rows = [(layer["name"], layer["model"], layer["paper"], layer["blocks"], ", ".join(states(words, layer))) for layer in facts["layers"]]
    kinds = [(item["type"], item["model"], item["paper"], item["blocks"]) for item in facts["entities"]]
    return [f"## {words['layers']}", "", *table(words, words["layer_head"], rows),
            f"## {words['entities']}", "", *table(words, words["entity_head"], kinds)]


def block_row(words: Words, block: Mapping[str, Any]) -> tuple[str, ...]:
    """Name, references, quantity in model space and in paper space, leaders that show it, remarks."""
    said = [words["external"].format(path=block["path"] or "?")] if block["external"] or block["path"] else []
    said += [words["undefined"]] if not block["defined"] else []
    said += [words["endless"]] if block["endless"] else []
    said += [words["variants"].format(n=block["variants"])] if block["variants"] else []
    return (block["name"], str(block["placed"]), quantity(words, block["model"], block["model_hidden"]),
            quantity(words, block["paper"], block["paper_hidden"]), str(block["leaders"]), "; ".join(said))


def _blocks(words: Words, facts: Mapping[str, Any]) -> list[str]:
    rows = [block_row(words, block) for block in facts["blocks"]]
    return [f"## {words['blocks']}", "", *([words["block_note"], ""] if rows else []), *table(words, words["block_head"], rows)]


def attributes(words: Words, part: Part) -> str:
    said = [f"{tag} = {text}" + (f" ({words['origins'][origin]})" if origin else "") for (tag, text), origin in zip(part.attributes, part.origins, strict=True)]
    return "; ".join([*said, *([f"({words['hidden_attribute']}: {', '.join(part.hidden_attributes)})"] if part.hidden_attributes else [])])


def _groups(words: Words, layer: Callable[[str], str], found: Sequence[Part]) -> list[tuple[str, ...]]:
    rows: list[tuple[str, ...]] = []
    for part in found:
        more = part.references - len(part.handles[:5])
        handles = " ".join(part.handles[:5]) + (f" {words['and'].format(n=more)}" if more > 0 else "")
        number = part.numbers
        rows.append((part.block, quantity(words, number["model"], number["model_hidden"]), quantity(words, number["paper"], number["paper_hidden"]),
                     spots(part.places, lambda item: place(words, item)), spots(part.layers, layer), handles, attributes(words, part)))
    return rows


def _attributes(words: Words, facts: Mapping[str, Any], found: Sequence[Part]) -> list[str]:
    layer = _marked(words, facts)
    rows, shown_by = _groups(words, layer, [part for part in found if part.attributes]), _groups(words, layer, parts(facts, "leader_blocks"))
    lines = [f"## {words['parts']}", "", *(table(words, words["part_head"], rows, "parts.csv") if rows else [words["parts_none"], ""])]
    return [*lines, *([f"## {words['leaders']}", "", words["leader_note"], "", *table(words, words["leader_head"], shown_by)] if shown_by else [])]


def measured(words: Words, row: Sequence[Any]) -> str:
    """The value, and what the style does to it before the drawing shows it."""
    value, factor = row[4], row[8]
    size = f"{shown(value)}{'°' if row[3] == 'ANGULAR' else ''}{' *' if row[5] == 'CALCULATED' else ''}" if value is not None else words["missing"]
    style = [words["factor"].format(factor=shown(factor))] if factor is not None else []
    style += [words["settings"][name].format(v=text) for name, text in row[9]]
    return f"{size} ({'; '.join([*style, words['not_applied']])})" if style else str(size)


def _dimensions(words: Words, facts: Mapping[str, Any]) -> list[str]:
    layer = _marked(words, facts)
    rows = [(words["kinds"][row[3]], measured(words, row), words["blank"] if row[6] == " " else row[6], row[10], row[7], layer(row[1]), place(words, row[2]), row[0])
            for row in facts["dimensions"]]
    return [f"## {words['dimensions']}", "", *([words["dimension_note"], ""] if rows else []),
            *table(words, words["dimension_head"], rows, "dimensions.csv")]


def _hidden(words: Words, facts: Mapping[str, Any]) -> list[str]:
    rows = []
    for item in facts["hidden"]:
        handles = item["handles"][:HANDLES]
        more = item["count"] - len(handles)
        rows.append((item["type"], item["block"], item["count"], spots(dict(item["layers"])), ", ".join(place(words, where) for where in item["places"]),
                     " ".join(handles) + (f" {words['and'].format(n=more)}" if more > 0 else "")))
    return [f"## {words['hidden']}", "", words["hidden_note"], "", *table(words, words["hidden_head"], rows)] if rows else []


def not_read(words: Words, facts: Mapping[str, Any]) -> list[str]:
    rows = [(item["type"], item["count"], ", ".join(item["layers"]), words["why"][item["why"]]) for item in facts["not_read"]]
    rows += [(block["name"], block["placed"], "", words["external"].format(path=block["path"] or "?")) for block in facts["blocks"] if block["external"]]
    sections = {key: value for key, value in facts["notices"].items() if key == "SECTIONS_NOT_READ"}
    return [f"## {words['not_read']}", "", *(table(words, words["not_read_head"], rows) if rows else [words["all_read"], ""]), words["always"], "",
            words["not_evaluated"], "", *(line for key, value in sections.items() for line in (notice(words, key, value), ""))]


def _preview(words: Words, facts: Mapping[str, Any]) -> list[str]:
    made = facts["preview"]
    said = words["preview_none"].get(facts["preview_reason"], "") if made is None else words["preview_file"].format(place=words["places"][made["place"]])
    return [f"## {words['preview']}", "", said, "", *([words["preview_partial"], ""] if made is not None and not made["whole"] else [])]


def _markdown(title: str, read: Read, found: Sequence[Part], language: str) -> str:
    words, facts, item = WORDS[language], read.facts, read.document
    marked = _marked(words, facts)
    texts = [(place(words, where), marked(layer), f"{kind} ({words['hidden_attribute']})" if hidden else kind, handle, f"{tag} = {text}" if tag else text)
             for handle, layer, kind, where, tag, text, hidden in read.texts]
    lines = [f"# {words['title']}: {plain(visible(title))}", "",
             words["source"].format(title=plain(item.title), file=plain(item.file_name), version=item.version, sha=item.sha256), "",
             words["method"], "", *notices(words, facts), *_file(words, facts), *_preview(words, facts), *_layers(words, facts), *_blocks(words, facts),
             *_attributes(words, facts, found), *_dimensions(words, facts), f"## {words['texts']}", "", *table(words, words["text_head"], texts, "texts.csv"),
             *_hidden(words, facts), *not_read(words, facts)]
    return "\n".join(lines)


def _parts_file(found: Sequence[Part], sha: str) -> bytes:
    """One column for each attribute, up to a limit; the others together in the last one."""
    tags = list(dict.fromkeys(tag for part in found for tag, _ in part.attributes))
    own, rest = tags[:TAGS], set(tags[TAGS:])
    rows: list[Sequence[object]] = [("block", "quantity_model_space", "quantity_paper_space",
                                     "of_model_space_on_layers_off_or_frozen", "of_paper_space_on_layers_off_or_frozen", "references", "places", "layers", "handles",
                                     *(f"attribute {tag}" for tag in own), *(["other_attributes"] if rest else []), "hidden_attributes", "file_sha256")]
    for part in found:
        values: dict[str, str] = {}
        for (tag, text), origin in zip(part.attributes, part.origins, strict=True):
            said = f"{text} ({_ORIGINS[origin]})" if origin else text
            values[tag] = f"{values[tag]} / {said}" if tag in values else said
        more = part.references - len(part.handles[:HANDLES])
        rows.append((part.block, *("not countable" if number is None else number for number in part.numbers.values()), part.references,
                     spots(part.places), spots(part.layers), " ".join(part.handles[:HANDLES]) + (f" (+{more})" if more > 0 else ""),
                     *(values.get(tag, "") for tag in own),
                     *(["; ".join(f"{tag} = {text}" for tag, text in values.items() if tag in rest)] if rest else []), "; ".join(part.hidden_attributes), sha))
    return csv_file(rows)


def _texts_file(read: Read, sha: str) -> bytes:
    off = _off(read.facts, "off", "frozen")
    return csv_file([("handle", "layer", "layer_state", "type", "place", "tag", "text", "attribute_state", "file_sha256"),
                     *((*row[:2], off.get(row[1], ""), *row[2:6], row[6].lower(), sha) for row in read.texts)])


def _dimensions_file(facts: Mapping[str, Any], sha: str) -> bytes:
    off = _off(facts, "off", "frozen")
    return csv_file([("handle", "layer", "layer_state", "place", "type", "measured", "origin", "overridden_text", "shown_in_the_drawing", "style", "length_factor",
                      "style_changes_the_number", "file_sha256"),
                     *((*row[:2], off.get(row[1], ""), *row[2:4], shown(row[4]), *row[5:7], row[10], row[7], shown(row[8]),
                        "; ".join(f"{name} {text}" for name, text in row[9]), sha) for row in facts["dimensions"])])


def drawing_report(given: ToolInput) -> ToolResult:
    read = drawing(given, "drawing")
    facts, sha, found = read.facts, read.document.sha256, parts(read.facts)
    record = {**{key: value for key, value in facts.items() if key not in {"schema", "preview"}}, "schema": "pados.drawing-report.v3",
              "source": read.source, "texts": read.texts,
              "columns": {"texts": ["handle", "layer", "type", "place", "tag", "text", "attribute_state"],
                          "dimensions": ["handle", "layer", "place", "type", "measured", "origin", "override", "style", "length_factor",
                                         "style_changes_the_number", "shown_in_the_drawing"]}}
    files = {
        "report.md": _markdown(given.title, read, found, str(given.values.get("language") or "zh")).encode("utf-8"),
        "parts.csv": _parts_file(found, sha),
        "texts.csv": _texts_file(read, sha), "dimensions.csv": _dimensions_file(facts, sha),
        "result.json": data_file(record)}
    if facts["preview"] is not None:
        files["preview.svg"] = svg(facts["preview"], read.document.title)
    if sum(map(len, files.values())) > OUTPUT_MAX_BYTES:
        raise ToolRefused("OUTPUT_TOO_LARGE")
    return ToolResult(Outcome.PARTIAL if read.incomplete else Outcome.COMPLETE, files, {
        "source_sha256": sha, "layers": len(facts["layers"]), "blocks": len(facts["blocks"]), "texts": len(read.texts),
        "dimensions": len(facts["dimensions"]), "overridden_dimensions": sum(1 for row in facts["dimensions"] if row[6]),
        "hidden_objects": sum(item["count"] for item in facts["hidden"]), "types_not_read": len(facts["not_read"]), "notices": sorted(facts["notices"])})
