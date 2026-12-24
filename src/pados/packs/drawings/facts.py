# SPDX-License-Identifier: AGPL-3.0-only
"""``read_drawing``: DXF bytes to one JSON record of what the drawing says and of what was not read.

This is the only entry that touches the bytes of a file. It runs in the contained worker of the import. The kinds of work
get the record, never the file.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pados.packs.drawings.blocks import (
    FROZEN,
    INHERIT,
    MANY,
    MODEL,
    NONE,
    OFF,
    PAPER,
    PICTURE,
    SHOWN,
    Counts,
    Uses,
    count_uses,
    times,
)
from pados.packs.drawings.entity import Settings
from pados.packs.drawings.errors import DrawingError
from pados.packs.drawings.preview import spread
from pados.packs.drawings.reader import (
    LISTED,
    Attribute,
    Drawing,
    Group,
    PartKey,
    Seen,
    read,
)
from pados.packs.drawings.tags import Tag, Value, real, whole
from pados.packs.drawings.texts import MARKED, cut, paragraph

SCHEMA = "pados.drawing/v3"  # the same number as in DRAWING_PARSER_VERSION, or importing a file again changes nothing
MAX_BYTES = 50 * 1024 * 1024
MAX_RECORD = 2_500_000  # bytes as JSON: every file of a report together may have eight million
RELEASES = {"AC1006": "R10", "AC1009": "R11/R12", "AC1012": "R13", "AC1014": "R14", "AC1015": "2000", "AC1018": "2004",
            "AC1021": "2007", "AC1024": "2010", "AC1027": "2013", "AC1032": "2018"}
_SOLIDS = ("3DSOLID", "BODY", "REGION", "SURFACE", "EXTRUDEDSURFACE", "LOFTEDSURFACE", "REVOLVEDSURFACE", "SWEPTSURFACE",
           "PLANESURFACE", "NURBSURFACE", "MESH", "POLYLINE_MESH")
_PICTURES = ("IMAGE", "PDFUNDERLAY", "DWFUNDERLAY", "DGNUNDERLAY", "PDFREFERENCE", "POINTCLOUD", "POINTCLOUDEX", "ACDBPOINTCLOUDEX")
# type -> why it is only counted. A type that is in neither list is OTHER: nothing is left out without a word.
_NOT_READ = {**dict.fromkeys(_SOLIDS, "SOLID"), **dict.fromkeys(_PICTURES, "PICTURE"), **dict.fromkeys(("HATCH", "MPOLYGON", "WIPEOUT"), "FILL"),
             **dict.fromkeys(("OLEFRAME", "OLE2FRAME"), "EMBEDDED"), **dict.fromkeys(("MULTILEADER", "MLEADER", "TOLERANCE"), "TEXT_ONLY"),
             **dict.fromkeys(("MLINE", "SHAPE", "RAY", "XLINE", "HELIX"), "LINES"), "ACAD_PROXY_ENTITY": "PROXY", "VIEWPORT": "VIEW"}
_READ = frozenset({"LINE", "POINT", "3DFACE", "SOLID", "TRACE", "CIRCLE", "ARC", "ELLIPSE", "LWPOLYLINE", "POLYLINE", "SPLINE", "LEADER", "TEXT",
                   "MTEXT", "ATTDEF", "ATTRIB", "INSERT", "ACAD_TABLE", "DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION"})


def read_drawing(data: bytes) -> dict[str, Any]:
    if data[:2] == b"AC" and data[2:6].isdigit():
        raise DrawingError("DRAWING_FORMAT_NOT_READ")  # a DWG with the wrong name
    if len(data) > MAX_BYTES:
        raise DrawingError("DRAWING_TOO_LARGE")
    drawing = read(data)
    uses = count_uses(_edges(drawing), set(drawing.blocks))
    seen = spread(drawing, uses.endless)
    record = {
        "schema": SCHEMA, "format": _format(drawing), "units": _units(drawing),
        "extents": {"stated": _stated_extents(drawing), "calculated": seen["extents"], "reason": seen["extents_reason"]},
        "layers": _layers(drawing), "entities": _entities(drawing), "blocks": _blocks(drawing, uses),
        "parts": _parts(drawing, uses, drawing.parts), "leader_blocks": _parts(drawing, uses, drawing.leader_blocks),
        "dimensions": _dimensions(drawing), "hidden": _hidden(drawing),
        "not_read": _not_read(drawing), "notices": _notices(drawing, uses, seen), "preview": seen["preview"], "preview_reason": seen["reason"]}
    texts = [[item.handle, item.layer, item.kind, place_name(drawing, item.place), item.tag, item.text,
              "HIDDEN" if item.hidden else ""] for item in drawing.texts]
    marked = _marked(record, texts)
    if marked:
        record = {**record, "notices": {**record["notices"], "UNSEEN_SIGNS": marked}}
    if _size(record, texts) > MAX_RECORD:
        record = {**record, **{name: [{**item, "handles": item["handles"][:LISTED]} for item in record[name]] for name in ("parts", "leader_blocks", "hidden")}}
    if _size(record, texts) > MAX_RECORD and record["preview"] is not None:
        record = {**record, "preview": None, "preview_reason": "TOO_MUCH"}
    if _size(record, texts) > MAX_RECORD:
        raise DrawingError("DRAWING_TOO_COMPLEX")
    return {**record, "texts": texts}


def _marked(*parts: Any) -> int:
    """How many different words of the record have a sign that nobody sees and that is therefore shown as its number."""
    found, left = set[str](), list(parts)
    while left:
        item = left.pop()
        if isinstance(item, str) and MARKED.search(item):
            found.add(item)
        elif isinstance(item, dict | list):
            left += item.values() if isinstance(item, dict) else item
    return len(found)


def _size(*parts: Any) -> int:
    return len(json.dumps(parts, ensure_ascii=False).encode("utf-8", "replace"))


def place_name(drawing: Drawing, place: str) -> str:
    """``MODEL``, ``PAPER`` or ``BLOCK name``: no name of a block can look like one of the other two."""
    return "MODEL" if place == MODEL else "PAPER" if place == PAPER else f"BLOCK {block_name(drawing, place)}"


def block_name(drawing: Drawing, key: str) -> str:
    """The name that a person knows: a changed dynamic block has the name of the block that it came from."""
    key = drawing.variants.get(key, key).upper()
    return drawing.blocks[key].name if key in drawing.blocks else key


def _text(value: Value | None) -> str:
    return value.decode("ascii", "replace").strip()[:40] if isinstance(value, bytes) else "" if value is None else str(value)


def _first(drawing: Drawing, name: bytes) -> Value | None:
    found: list[Tag] | None = drawing.header.get(name)
    return found[0][1] if found else None


def _format(drawing: Drawing) -> dict[str, Any]:
    version, decoder = _text(_first(drawing, b"$ACADVER")), drawing.decoder
    return {"version": version, "release": RELEASES.get(version, ""), "binary": drawing.binary, "code_page": decoder.stated,
            "encoding": "utf-8" if decoder.unicode else decoder.page or ""}


def _units(drawing: Drawing) -> dict[str, Any]:
    raw, system = _first(drawing, b"$INSUNITS"), _first(drawing, b"$MEASUREMENT")
    return {"code": None if raw is None else whole(raw, -1), "system": None if system is None else whole(system, -1)}


def _stated_extents(drawing: Drawing) -> list[float] | None:
    """What the program that saved the file wrote. Before the first save it is 1E20, which says nothing."""
    found: list[float | None] = []
    for name in (b"$EXTMIN", b"$EXTMAX"):
        given = dict(reversed(drawing.header.get(name, [])))
        found += [real(given[code]) if code in given else None for code in (10, 20)]
    clean = [value for value in found if value is not None]
    return clean if len(clean) == 4 and clean[0] <= clean[2] and clean[1] <= clean[3] else None


def _layers(drawing: Drawing) -> list[dict[str, Any]]:
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {"model": 0, "paper": 0, "blocks": 0})
    for (place, layer, _), count in drawing.counts.items():
        counts[layer.upper()]["model" if place == MODEL else "paper" if place == PAPER else "blocks"] += count
    return [{"name": layer.name, "defined": layer.defined, "shown": layer.shown, "frozen": layer.frozen, "locked": layer.locked,
             "frozen_new": layer.frozen_new, "plotted": layer.plotted, **counts[key]} for key, layer in drawing.layers.items()]


def _entities(drawing: Drawing) -> list[dict[str, Any]]:
    found: dict[str, dict[str, int]] = defaultdict(lambda: {"model": 0, "paper": 0, "blocks": 0})
    for (place, _, kind), count in drawing.counts.items():
        found[kind]["model" if place == MODEL else "paper" if place == PAPER else "blocks"] += count
    return [{"type": kind, **found[kind]} for kind in sorted(found)]


def _states(drawing: Drawing, place: str, layers: Mapping[str, int]) -> Counts:
    """How many stand on layers in each state. In a block, layer 0 is the layer of whatever holds the block."""
    found: dict[str, int] = defaultdict(int)
    for name, count in layers.items():
        layer = drawing.layers[name.upper()]
        inherits = name == "0" and place not in {MODEL, PAPER}
        found[INHERIT if inherits else FROZEN if layer.frozen else SHOWN if layer.shown else OFF] += count
    return found


def _edges(drawing: Drawing) -> dict[str, dict[str, Counts]]:
    found: dict[str, dict[str, Counts]] = {}
    for place, inside in drawing.inside.items():
        layers: dict[str, Counter[str]] = defaultdict(Counter)
        for (block, layer), count in inside.items():
            layers[block][layer] += count
        found[place] = {block: _states(drawing, place, counts) for block, counts in layers.items()}
    return found


def _quantity(uses: Uses, key: str, own: Counts | None = None) -> dict[str, int | None]:
    """How often a block is there, or with ``own`` what stands in it; and how much of that is on layers that are off or
    frozen. None: it stands inside a block that contains itself, so there is no number."""
    if key in uses.endless or key in uses.unknown:
        return dict.fromkeys(("model", "paper", "model_hidden", "paper_hidden"))
    found: dict[str, int | None] = {}
    for where, placed in (("model", uses.model), ("paper", uses.paper)):
        counts = placed.get(key, NONE) if own is None else times({SHOWN: 1} if key == {"model": MODEL, "paper": PAPER}[where] else placed.get(key, NONE), own)
        found[where] = min(MANY, sum(counts.values()))
        found[f"{where}_hidden"] = min(MANY, sum(count for state, count in counts.items() if state != SHOWN))
    return found


def _blocks(drawing: Drawing, uses: Uses) -> list[dict[str, Any]]:
    """Without the unnamed blocks that hold the picture of a dimension, a table or a hatch, and without the arrows of
    dimensions. A variant counts for its block."""
    direct: dict[str, int] = defaultdict(int)
    arrows = set()
    for place, inside in drawing.inside.items():
        for (key, _), count in inside.items():
            if place.startswith(PICTURE):
                arrows.add(key)
            else:
                direct[key] += count
    leaders: Counter[str] = Counter()
    for (_, key, _), group in drawing.leader_blocks.items():
        leaders[key] += group.references
    found: dict[str, dict[str, Any]] = {}
    for key in dict.fromkeys([*drawing.blocks, *sorted(direct)]):
        shown = drawing.variants.get(key, key)
        if shown.startswith("*") and not shown.startswith("*U") or key in arrows and key not in direct:
            continue
        block, quantity = drawing.blocks.get(key), _quantity(uses, key)
        name = block_name(drawing, key)
        entry = found.setdefault(name.upper(), {"name": name, "defined": False, "external": False, "path": "", "endless": False,
                                                "variants": 0, "placed": 0, "leaders": 0, "model": 0, "paper": 0, "model_hidden": 0, "paper_hidden": 0})
        entry["defined"] = entry["defined"] or block is not None
        entry["external"] = entry["external"] or (block is not None and block.external)
        entry["path"], entry["endless"] = entry["path"] or (block.path if block else ""), entry["endless"] or key in uses.endless
        entry["variants"], entry["placed"] = entry["variants"] + (key in drawing.variants), entry["placed"] + direct.get(key, 0)
        entry["leaders"] += leaders[key]
        for where, number in quantity.items():
            entry[where] = None if number is None or entry[where] is None else entry[where] + number
    return list(found.values())


def _pairs(own: Sequence[Attribute], constants: Sequence[Attribute]) -> list[list[str]]:
    """Tag and text; and when a tag has a value of the insertion and a constant of the block, which of the two it is."""
    both = {tag for tag, _, _ in own} & {tag for tag, _, _ in constants}
    return [[tag, text, *([origin] if tag in both else [])] for origin, found in (("OWN", own), ("CONSTANT", constants)) for tag, text, _ in found]


def _parts(drawing: Drawing, uses: Uses, groups: Mapping[PartKey, Group]) -> list[dict[str, Any]]:
    """An attribute that is the same in every copy stands only in the definition of the block; it is a fact of each part."""
    found, size = [], 0
    for (place, key, own), group in groups.items():
        constants = [item for item in drawing.constants.get(key, ()) if item not in own]
        attributes = [*own, *constants]
        size += sum(len(tag) + len(text) for tag, text, _ in attributes)
        if size > MAX_RECORD:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        found.append({"block": block_name(drawing, key), "place": place_name(drawing, place), "attributes": _pairs(own, constants),
                      "hidden_attributes": [tag for tag, _, hidden in attributes if hidden], "count": sum(group.layers.values()),
                      **_quantity(uses, place, _states(drawing, place, group.layers)), "handles": group.handles, "references": group.references,
                      "layers": _by_name(group)})
    return found


def _by_name(group: Group | Seen) -> list[list[Any]]:
    return [[name, group.layers[name]] for name in sorted(group.layers)]


def _signed(value: float) -> str:
    return format(value, "+.10g") if value else "0"


def _shown_as(drawing: Drawing, settings: Settings) -> list[list[str]]:
    """What the style of a dimension does to the number that the drawing shows. PADOS says it and does not apply it."""
    def number(code: int) -> float:
        return real(settings.get(code), 0.0) or 0.0

    def text(code: int) -> str:
        return cut(paragraph(drawing.decoder(settings.get(code))), 255)

    found = []
    if number(71) or number(72):
        found.append(["LIMITS" if number(72) else "TOLERANCE", f"{_signed(number(47))}/{_signed(-number(48))}"])
    if number(45):
        found.append(["ROUNDED", format(number(45), ".10g")])
    if text(3) not in {"", "<>"}:
        found.append(["AFFIX", text(3)])
    if number(170):
        found.append(["ALTERNATE", f"{number(143):.10g} {text(4)}".strip()])
    return found


def _dimensions(drawing: Drawing) -> list[list[Any]]:
    rows = []
    for item in drawing.dimensions:
        factor = real(item.settings.get(144), 1.0)
        factor = None if factor == 1.0 else factor
        rows.append([item.handle, item.layer, place_name(drawing, item.place), item.kind, item.measured, item.origin, item.override, item.style,
                     factor, _shown_as(drawing, item.settings), drawing.pictured.get(item.picture, "")])
    return rows


def _hidden(drawing: Drawing) -> list[dict[str, Any]]:
    """Objects that are switched off one by one. They are in no quantity, no list, no extents and no preview."""
    found: dict[tuple[str, str], Seen] = defaultdict(Seen)
    for (kind, name), seen in drawing.hidden.items():
        known = found[kind, block_name(drawing, name.upper()) if name else ""]
        known.count, known.handles = known.count + seen.count, [*known.handles, *seen.handles]
        known.layers.update(seen.layers)
        known.places.update(seen.places)
    return [{"type": kind, "block": name, "count": seen.count, "layers": _by_name(seen), "handles": seen.handles,
             "places": sorted({place_name(drawing, place) for place in seen.places})} for (kind, name), seen in sorted(found.items())]


def _not_read(drawing: Drawing) -> list[dict[str, Any]]:
    found: dict[str, Counter[str]] = defaultdict(Counter)
    for (_, layer, kind), count in sorted(drawing.counts.items()):
        if kind not in _READ:
            found[kind][layer] += count
    listed: list[dict[str, Any]] = [{"type": kind, "why": _NOT_READ.get(kind, "OTHER"), "count": sum(layers.values()), "layers": sorted(layers)}
                                    for kind, layers in found.items()]
    if drawing.proxies:
        listed.append({"type": "ACAD_PROXY_OBJECT", "why": "PROXY", "count": drawing.proxies, "layers": []})
    return listed


def _names(names: Iterable[str]) -> list[str]:
    return sorted(set(names))


def _notices(drawing: Drawing, uses: Uses, spread_out: dict[str, Any]) -> dict[str, Any]:
    """Only what there is to say; an empty record means that nothing was in the way."""
    decoder = drawing.decoder
    missing = _names(key for inside in drawing.inside.values() for key, _ in inside if key not in drawing.blocks)
    styles = _names(item.style for item in drawing.dimensions if item.style and item.style.upper() not in drawing.styles)
    mode = whole(_first(drawing, b"$ATTMODE"), 1)
    found = {
        "END_MISSING": not drawing.ended, "TEXT_DAMAGED": decoder.damaged, "TEXT_BY_CODE_PAGE": decoder.by_page, "TEXT_CUT": decoder.cut,
        "CODE_PAGE_UNKNOWN": bool(decoder.damaged) and not decoder.unicode and decoder.page is None, "CODE_PAGE_DOUBTFUL": decoder.doubtful(),
        "COORDINATES_NOT_USABLE": drawing.unusable.count + spread_out["far"], "COORDINATES_NOT_USABLE_AT": drawing.unusable.handles[:LISTED],
        "BLOCKS_ENDLESS": _names(block_name(drawing, key) for key in uses.endless), "BLOCKS_MISSING": missing,
        "HIDDEN_OBJECTS": sum(seen.count for seen in drawing.hidden.values()), "HIDDEN_ATTRIBUTES": sum(1 for item in drawing.texts if item.hidden),
        "ATTRIBUTES_ALL_SHOWN": mode == 2, "ATTRIBUTES_NOT_SHOWN": mode == 0, "BLOCKS_CLIPPED": drawing.clips,
        "VIEWPORT_LAYERS": drawing.viewports, "LEADERS_NOT_READ": drawing.leaders, "STYLES_MISSING": styles,
        "SECTIONS_NOT_READ": _names(drawing.skipped)}
    return {key: value for key, value in found.items() if value}
