# SPDX-License-Identifier: AGPL-3.0-only
"""``read_drawing``: DXF bytes to one JSON record of what the drawing says and of what was not read.

This is the only entry that touches the bytes of a file. It runs in the contained worker of the import. The kinds of work
get the record, never the file.
"""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from pados.packs.drawings.blocks import MODEL, PAPER, PICTURE, Uses, count_uses
from pados.packs.drawings.errors import DrawingError
from pados.packs.drawings.preview import spread
from pados.packs.drawings.reader import LISTED, Drawing, Seen, read
from pados.packs.drawings.tags import Tag, Value, real, whole

SCHEMA = "pados.drawing/v1"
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
    uses = count_uses(drawing.inside, set(drawing.blocks))
    seen = spread(drawing, uses.endless)
    record = {
        "schema": SCHEMA, "format": _format(drawing), "units": _units(drawing),
        "extents": {"stated": _stated_extents(drawing), "calculated": seen["extents"], "reason": seen["extents_reason"]},
        "layers": _layers(drawing), "entities": _entities(drawing), "blocks": _blocks(drawing, uses),
        "parts": _parts(drawing, uses), "dimensions": _dimensions(drawing), "not_read": _not_read(drawing),
        "notices": _notices(drawing, uses, seen), "preview": seen["preview"], "preview_reason": seen["reason"]}
    texts = [[item.handle, item.layer, item.kind, place_name(drawing, item.place), item.tag, item.text] for item in drawing.texts]
    if _size(record, texts) > MAX_RECORD and record["preview"] is not None:
        record = {**record, "preview": None, "preview_reason": "TOO_MUCH"}
    if _size(record, texts) > MAX_RECORD:
        raise DrawingError("DRAWING_TOO_COMPLEX")
    return {**record, "texts": texts}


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
             "plotted": layer.plotted, **counts[key]} for key, layer in drawing.layers.items()]


def _entities(drawing: Drawing) -> list[dict[str, Any]]:
    found: dict[str, dict[str, int]] = defaultdict(lambda: {"model": 0, "paper": 0, "blocks": 0})
    for (place, _, kind), count in drawing.counts.items():
        found[kind]["model" if place == MODEL else "paper" if place == PAPER else "blocks"] += count
    return [{"type": kind, **found[kind]} for kind in sorted(found)]


def _quantity(uses: Uses, key: str) -> dict[str, int | None]:
    """None: the block stands inside a block that contains itself, so there is no number."""
    unsure = key in uses.endless or key in uses.unknown
    return {"model": None if unsure else uses.model.get(key, 0), "paper": None if unsure else uses.paper.get(key, 0)}


def _blocks(drawing: Drawing, uses: Uses) -> list[dict[str, Any]]:
    """Without the unnamed blocks that hold the picture of a dimension, a table or a hatch, and without the arrows of
    dimensions. A variant counts for its block."""
    direct: dict[str, int] = defaultdict(int)
    arrows = set()
    for place, inside in drawing.inside.items():
        for key, count in inside.items():
            if place.startswith(PICTURE):
                arrows.add(key)
            else:
                direct[key] += count
    found: dict[str, dict[str, Any]] = {}
    for key in dict.fromkeys([*drawing.blocks, *sorted(direct)]):
        shown = drawing.variants.get(key, key)
        if shown.startswith("*") and not shown.startswith("*U") or key in arrows and key not in direct:
            continue
        block, quantity = drawing.blocks.get(key), _quantity(uses, key)
        name = block_name(drawing, key)
        entry = found.setdefault(name.upper(), {"name": name, "defined": False, "external": False, "path": "", "endless": False,
                                                "variants": 0, "placed": 0, "model": 0, "paper": 0})
        entry["defined"] = entry["defined"] or block is not None
        entry["external"] = entry["external"] or (block is not None and block.external)
        entry["path"], entry["endless"] = entry["path"] or (block.path if block else ""), entry["endless"] or key in uses.endless
        entry["variants"], entry["placed"] = entry["variants"] + (key in drawing.variants), entry["placed"] + direct.get(key, 0)
        for where, number in quantity.items():
            entry[where] = None if number is None or entry[where] is None else entry[where] + number
    return list(found.values())


def _parts(drawing: Drawing, uses: Uses) -> list[dict[str, Any]]:
    found = []
    for (place, key, attributes), group in drawing.parts.items():
        outer = {"model": 1, "paper": 0} if place == MODEL else {"model": 0, "paper": 1} if place == PAPER else _quantity(uses, place)
        found.append({"block": block_name(drawing, key), "place": place_name(drawing, place), "attributes": [list(pair) for pair in attributes],
                      "count": group.count, **{where: None if times is None else times * group.count for where, times in outer.items()},
                      "handles": group.handles, "references": group.references, "layers": sorted(group.layers)[:LISTED]})
    return found


def _dimensions(drawing: Drawing) -> list[list[Any]]:
    return [[item.handle, item.layer, place_name(drawing, item.place), item.kind, item.measured, item.origin, item.override,
             item.style, item.factor] for item in drawing.dimensions]


def _not_read(drawing: Drawing) -> list[dict[str, Any]]:
    found: dict[str, Seen] = defaultdict(Seen)
    for (_, layer, kind), count in sorted(drawing.counts.items()):
        if kind not in _READ:
            found[kind].count += count
            found[kind].layers.add(layer)
    listed = [{"type": kind, "why": _NOT_READ.get(kind, "OTHER"), "count": seen.count, "layers": sorted(seen.layers)[:LISTED]}
              for kind, seen in found.items()]
    if drawing.proxies:
        listed.append({"type": "ACAD_PROXY_OBJECT", "why": "PROXY", "count": drawing.proxies, "layers": []})
    return listed


def _notices(drawing: Drawing, uses: Uses, seen: dict[str, Any]) -> dict[str, Any]:
    """Only what there is to say; an empty record means that nothing was in the way."""
    decoder = drawing.decoder
    missing = sorted({key for inside in drawing.inside.values() for key in inside if key not in drawing.blocks})
    found = {
        "END_MISSING": not drawing.ended, "TEXT_DAMAGED": decoder.damaged, "TEXT_BY_CODE_PAGE": decoder.by_page, "TEXT_CUT": decoder.cut,
        "CODE_PAGE_UNKNOWN": bool(decoder.damaged) and not decoder.unicode and decoder.page is None, "CODE_PAGE_DOUBTFUL": decoder.doubtful(),
        "COORDINATES_NOT_USABLE": drawing.unusable.count + seen["far"], "COORDINATES_NOT_USABLE_AT": drawing.unusable.handles,
        "BLOCKS_ENDLESS": [block_name(drawing, key) for key in sorted(uses.endless)][:LISTED], "BLOCKS_MISSING": missing[:LISTED],
        "SECTIONS_NOT_READ": sorted(set(drawing.skipped))[:LISTED]}
    return {key: value for key, value in found.items() if value}
