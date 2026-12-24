# SPDX-License-Identifier: AGPL-3.0-only
"""A DXF file to one ``Drawing``. The file is hostile: nothing in it is followed, opened or run, and every list has a limit.

Beyond a limit the whole drawing is refused, because a report of half a drawing looks like a report of all of it.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from pados.packs.drawings import texts
from pados.packs.drawings.blocks import MODEL, PAPER, PICTURE
from pados.packs.drawings.entity import (
    MAX_POINTS,
    OUTLINES,
    Entity,
    Unusable,
    dimension_kind,
    measured,
    old_polyline,
    outline,
    own_factor,
)
from pados.packs.drawings.errors import DrawingError
from pados.packs.drawings.geometry import (
    IDENTITY,
    Path,
    Placed,
    Point,
    Shape,
    usable,
)
from pados.packs.drawings.layout import places, written
from pados.packs.drawings.tags import BINARY, LARGEST, Tag, Value, real, tags, whole

MAX_ENTITIES, MAX_BLOCKS, MAX_LAYERS, MAX_TEXTS, MAX_DIMENSIONS = 500_000, 5_000, 5_000, 30_000, 10_000
MAX_PARTS, MAX_ATTRIBUTES, LISTED = 10_000, 200, 20
DIMENSIONS = frozenset({"DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION"})
_PARTS_OF = frozenset({"VERTEX", "ATTRIB", "SEQEND"})
_VARIABLES = frozenset({b"$ACADVER", b"$DWGCODEPAGE", b"$INSUNITS", b"$MEASUREMENT", b"$EXTMIN", b"$EXTMAX"})
_READ_SECTIONS = frozenset({"HEADER", "TABLES", "BLOCKS", "ENTITIES"})


@dataclass(frozen=True, slots=True)
class Text:
    handle: str
    layer: str
    kind: str
    place: str
    tag: str
    text: str


@dataclass(frozen=True, slots=True)
class Dimension:
    handle: str
    layer: str
    place: str
    kind: str
    measured: float | None
    origin: str
    override: str
    style: str
    factor: float | None


@dataclass(slots=True)
class Layer:
    name: str
    defined: bool = False
    shown: bool = True
    frozen: bool = False
    locked: bool = False
    plotted: bool = True


@dataclass(slots=True)
class Block:
    name: str
    base: tuple[float, float, float] = (0.0, 0.0, 0.0)
    external: bool = False
    path: str = ""


@dataclass(slots=True)
class Group:
    """The same block with the same attributes in the same place, however often it stands there."""

    count: int = 0
    references: int = 0
    handles: list[str] = field(default_factory=list)
    layers: set[str] = field(default_factory=set)


@dataclass(slots=True)
class Seen:
    count: int = 0
    handles: list[str] = field(default_factory=list)
    layers: set[str] = field(default_factory=set)

    def add(self, entity: Entity, layer: str) -> None:
        self.count += 1
        if entity.handle and len(self.handles) < LISTED:
            self.handles.append(entity.handle)
        if len(self.layers) < LISTED:
            self.layers.add(layer)


PartKey = tuple[str, str, tuple[tuple[str, str], ...]]  # place, block, attributes


@dataclass(slots=True)
class Drawing:
    decoder: texts.Decoder
    binary: bool
    header: dict[bytes, list[Tag]] = field(default_factory=dict)
    layers: dict[str, Layer] = field(default_factory=dict)
    blocks: dict[str, Block] = field(default_factory=dict)
    variants: dict[str, str] = field(default_factory=dict)  # an unnamed variant of a dynamic block -> the block it is of
    factors: dict[str, float] = field(default_factory=dict)  # dimension style -> its scale factor for lengths
    texts: list[Text] = field(default_factory=list)
    dimensions: list[Dimension] = field(default_factory=list)
    parts: dict[PartKey, Group] = field(default_factory=lambda: defaultdict(Group))
    inside: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    shapes: dict[str, list[Shape]] = field(default_factory=lambda: defaultdict(list))
    counts: Counter[tuple[str, str, str]] = field(default_factory=Counter)  # place, layer, type
    unusable: Seen = field(default_factory=Seen)
    proxies: int = 0
    skipped: list[str] = field(default_factory=list)
    ended: bool = False


def read(data: bytes) -> Drawing:
    drawing = Drawing(texts.Decoder("", False), data.startswith(BINARY))
    try:
        _Reader(drawing).run(tags(data))
    except (OverflowError, ZeroDivisionError):
        raise DrawingError("DRAWING_DAMAGED") from None
    return drawing


class _Reader:
    def __init__(self, drawing: Drawing) -> None:
        self.drawing, self.entities, self.points = drawing, 0, 0
        self.place = MODEL
        self.records: dict[str, str] = {}  # handle of a block record -> name
        self.repeats: list[tuple[str, str]] = []  # unnamed block, handle of the block it is a variant of

    # --- the file -----------------------------------------------------------------------------------------------------
    def run(self, stream: Iterator[Tag]) -> None:
        found = set()
        for code, value in stream:
            if code != 0:
                continue
            if value == b"EOF":
                self.drawing.ended = True
                break
            if value != b"SECTION":
                continue
            code, value = next(stream, (0, b""))
            section = value.decode("ascii", "replace").strip().upper() if code == 2 and isinstance(value, bytes) else ""
            found.add(section)
            self._section(section, stream)
        if not found & {"ENTITIES", "BLOCKS"}:
            raise DrawingError("DRAWING_DAMAGED")
        self.drawing.variants = {name: self.records[handle] for name, handle in self.repeats if handle in self.records}

    def _section(self, section: str, stream: Iterator[Tag]) -> None:
        if section == "HEADER":
            return self._header(stream)
        if section not in _READ_SECTIONS:
            self.drawing.skipped.append(texts.name(section)[:40] or "?")
        handle = {"TABLES": self._table, "BLOCKS": self._block_entity, "ENTITIES": self._entity}.get(section, self._other)
        self.place = MODEL
        pending: list[Entity] = []
        for entity in _entities(stream):
            if entity.kind in _PARTS_OF and pending and section in {"BLOCKS", "ENTITIES"}:
                pending.append(entity)
                continue
            if pending:
                self._compound(pending)
                pending = []
            if entity.kind in {"POLYLINE", "INSERT"} and section in {"BLOCKS", "ENTITIES"}:
                pending = [entity]
            else:
                handle(entity)
        if pending:
            self._compound(pending)
        return None

    def _header(self, stream: Iterator[Tag]) -> None:
        current: list[Tag] = []
        for code, value in stream:
            if code == 0:
                break
            if code == 9:
                current = self.drawing.header.setdefault(value, []) if value in _VARIABLES else []
            elif len(current) < 8:
                current.append((code, value))
        version, page = self.variable(b"$ACADVER"), self.variable(b"$DWGCODEPAGE")
        self.drawing.decoder = texts.Decoder(texts.clean(_ascii(page))[:40], _ascii(version) >= "AC1021")

    def variable(self, name: bytes) -> Value | None:
        found = self.drawing.header.get(name)
        return found[0][1] if found else None

    def _other(self, entity: Entity) -> None:
        self.drawing.proxies += entity.kind == "ACAD_PROXY_OBJECT"

    # --- tables -------------------------------------------------------------------------------------------------------
    def _table(self, entity: Entity) -> None:
        name = self.name(entity.first.get(2))
        if not name:
            return
        if entity.kind == "LAYER":
            layer = self.layer(name)
            layer.defined, layer.shown = True, whole(entity.first.get(62), 7) >= 0
            layer.frozen, layer.locked = entity.flag(70, 1), entity.flag(70, 4)
            layer.plotted = whole(entity.first.get(290), 1) != 0
        elif entity.kind == "BLOCK_RECORD" and len(self.records) < 2 * MAX_BLOCKS:
            self.records[entity.handle] = name
            if name.upper().startswith("*U"):
                self._variant(name, entity)
        elif entity.kind == "DIMSTYLE":
            factor = real(entity.first.get(144), 1.0)
            if factor is not None and factor != 1.0:
                self.drawing.factors[name.upper()] = factor

    def _variant(self, name: str, entity: Entity) -> None:
        """AutoCAD writes a changed dynamic block as ``*U12`` and names the original in the extended data."""
        ours = False
        for code, value in entity.extended:
            if code == 1001:
                ours = value == b"AcDbBlockRepBTag"
            elif ours and code == 1005 and isinstance(value, bytes):
                self.repeats.append((name.upper(), value.decode("ascii", "replace").strip().upper()))
                return

    def name(self, value: Value | None) -> str:
        return texts.name(self.drawing.decoder(value))

    def layer(self, name: str) -> Layer:
        """Names of layers and blocks are the same in capitals and small letters."""
        key = name.upper()
        found = self.drawing.layers.get(key)
        if found is None:
            if len(self.drawing.layers) >= MAX_LAYERS:
                raise DrawingError("DRAWING_TOO_COMPLEX")
            found = self.drawing.layers[key] = Layer(name)
        return found

    # --- blocks and entities ------------------------------------------------------------------------------------------
    def _block_entity(self, entity: Entity) -> None:
        if entity.kind == "BLOCK":
            self._open(entity)
        elif entity.kind == "ENDBLK":
            self.place = MODEL
        else:
            self._entity(entity)

    def _open(self, entity: Entity) -> None:
        name = self.name(entity.first.get(2))
        key = name.upper()
        if key.startswith(("*MODEL_SPACE", "$MODEL_SPACE")):
            self.place = MODEL
            return
        if key.startswith(("*PAPER_SPACE", "$PAPER_SPACE")):
            self.place = PAPER
            return
        if len(self.drawing.blocks) >= MAX_BLOCKS:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        try:
            base = entity.point(10) if 10 in entity.first else (0.0, 0.0, 0.0)
        except Unusable:
            self.drawing.unusable.add(entity, "0")
            base = (0.0, 0.0, 0.0)
        path = self.name(entity.first.get(1))
        self.drawing.blocks[key] = Block(name, base, bool(path) or entity.flag(70, 4 | 8), path)
        self.place = key

    def _seen(self, entity: Entity) -> tuple[str, str]:
        """Counts the entity and gives its place and layer."""
        self.entities += 1
        if self.entities > MAX_ENTITIES:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        layer = self.layer(self.name(entity.first.get(8)) or "0").name
        place = PAPER if self.place == MODEL and entity.flag(67, 1) else self.place
        kind = entity.kind
        if kind == "POLYLINE" and entity.flag(70, 16 | 64):
            kind = "POLYLINE_MESH"
        self.drawing.counts[place, layer, kind] += 1
        return place, layer

    def _entity(self, entity: Entity) -> None:
        if entity.kind in {"SEQEND", "VERTEX"}:
            return
        place, layer = self._seen(entity)
        if entity.kind in DIMENSIONS:
            self._dimension(entity, place, layer)
        elif entity.kind in {"TEXT", "ATTRIB", "ATTDEF", "MTEXT", "TOLERANCE", "MULTILEADER", "MLEADER"}:
            self._text(entity, place, layer)
        elif entity.kind in OUTLINES:
            self._path(entity, place, layer, lambda: outline(entity))
        elif entity.kind == "ACAD_TABLE":
            self._place_block(entity, place, layer, ())

    def _compound(self, members: list[Entity]) -> None:
        entity, rest = members[0], members[1:]
        place, layer = self._seen(entity)
        if entity.kind == "POLYLINE":
            if not entity.flag(70, 16 | 64):
                vertices = [item for item in rest if item.kind == "VERTEX"]
                self._path(entity, place, layer, lambda: old_polyline(entity, vertices))
            return
        found = [self._text(item, place, self.layer(self.name(item.first.get(8)) or "0").name)
                 for item in rest if item.kind == "ATTRIB"]
        if len(found) > MAX_ATTRIBUTES:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        self._place_block(entity, place, layer, tuple(found))

    def _path(self, entity: Entity, place: str, layer: str, points: Callable[[], list[Point]]) -> None:
        try:
            found = tuple(points())
        except Unusable:
            self.drawing.unusable.add(entity, layer)
            return
        self.points += len(found) + 1
        if self.points > MAX_POINTS:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        if not usable(found, 2 * LARGEST):
            self.drawing.unusable.add(entity, layer)
        elif found:
            self.drawing.shapes[place].append(Path(layer, found))

    # --- words --------------------------------------------------------------------------------------------------------
    def _raw(self, entity: Entity) -> str:
        kind = entity.kind
        codes = {"MTEXT": (3, 1), "MULTILEADER": (304,), "MLEADER": (304,)}.get(kind, (1,))
        parts = [value for wanted in codes for code, value in entity.tags if code == wanted and isinstance(value, bytes)]
        # A long text is cut into pieces of 250 bytes, which can cut a character of two bytes.
        joined = b"".join(parts if kind == "MTEXT" else parts[:1])
        shown = self.drawing.decoder(joined)
        if kind in {"MULTILEADER", "MLEADER"} and shown == "LEADER_LINE{":
            return ""
        return {"MTEXT": texts.paragraph, "TOLERANCE": texts.frame, "MULTILEADER": texts.paragraph,
                "MLEADER": texts.paragraph}.get(kind, texts.line)(shown)

    def _text(self, entity: Entity, place: str, layer: str) -> tuple[str, str]:
        shown = self._raw(entity)
        if len(shown) > texts.MAX_TEXT:
            shown = shown[:texts.MAX_TEXT]
            self.drawing.decoder.cut += 1
        tag = self.name(entity.first.get(2)) if entity.kind in {"ATTRIB", "ATTDEF"} else ""
        # The words in the picture of a dimension repeat the dimension, which has its own list.
        if (shown or tag) and not place.startswith(PICTURE):
            if len(self.drawing.texts) >= MAX_TEXTS:
                raise DrawingError("DRAWING_TOO_COMPLEX")
            self.drawing.texts.append(Text(entity.handle, layer, entity.kind, place, tag, shown))
        hidden = entity.kind in {"ATTRIB", "ATTDEF"} and entity.flag(70, 1)
        if shown and not hidden and entity.kind in {"TEXT", "ATTRIB", "MTEXT"}:
            self._words(entity, place, layer, shown)
        return tag, shown

    def _words(self, entity: Entity, place: str, layer: str, shown: str) -> None:
        try:
            found = written(entity, layer, shown)
        except Unusable:
            self.drawing.unusable.add(entity, layer)
            return
        self.points += len(found)
        if self.points > MAX_POINTS:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        self.drawing.shapes[place] += found

    # --- blocks in their places ---------------------------------------------------------------------------------------
    def _place_block(self, entity: Entity, place: str, layer: str, attributes: tuple[tuple[str, str], ...]) -> None:
        block = self.name(entity.first.get(2)).upper()
        array = entity.kind == "INSERT"
        columns, rows = ((max(1, whole(entity.first.get(code), 1)) for code in (70, 71)) if array else (1, 1))
        if block:
            self.drawing.inside[place][block] += columns * rows
        if array and not place.startswith(PICTURE):
            group = self.drawing.parts[place, block, attributes]
            if len(self.drawing.parts) > MAX_PARTS:
                raise DrawingError("DRAWING_TOO_COMPLEX")
            group.count, group.references = group.count + columns * rows, group.references + 1
            group.layers.add(layer)
            if entity.handle and len(group.handles) < LISTED:
                group.handles.append(entity.handle)
        try:
            matrices = places(entity, columns, rows)
        except Unusable:
            self.drawing.unusable.add(entity, layer)
            return
        self.points += len(matrices)
        if self.points > MAX_POINTS:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        self.drawing.shapes[place].append(Placed(layer, block, matrices, len(matrices) == columns * rows))

    def _dimension(self, entity: Entity, place: str, layer: str) -> None:
        drawing = self.drawing
        if len(drawing.dimensions) >= MAX_DIMENSIONS:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        kind, style = dimension_kind(entity), self.name(entity.first.get(3))
        value, origin = measured(entity, kind)
        raw = drawing.decoder(entity.first.get(1))
        # ``<>`` stands for the measured value, so alone it changes nothing. A blank hides the number.
        override = " " if raw and not raw.strip() else "" if raw.strip() == "<>" else texts.paragraph(raw)[:texts.MAX_TEXT]
        factor = own_factor(entity) or drawing.factors.get(style.upper())
        drawing.dimensions.append(Dimension(entity.handle, layer, place, kind, value, origin, override, style, factor))
        picture = self.name(entity.first.get(2)).upper()
        if picture.startswith(PICTURE):
            drawing.inside[place][picture] += 1
            drawing.shapes[place].append(Placed(layer, picture, (IDENTITY,)))


def _entities(stream: Iterator[Tag]) -> Iterator[Entity]:
    """The entities up to ENDSEC, or to the end of a file that stops before it."""
    kind, own = "", list[Tag]()
    for code, value in stream:
        if code != 0:
            own.append((code, value))
            continue
        if kind:
            yield Entity(kind, own)
        kind, own = texts.name(_ascii(value)).upper()[:60] or "?", []
        if kind == "ENDSEC":
            return
    if kind:
        yield Entity(kind, own)


def _ascii(value: Value | None) -> str:
    return value.decode("ascii", "replace").strip() if isinstance(value, bytes) else ""
