# SPDX-License-Identifier: AGPL-3.0-only
"""A DXF file to one ``Drawing``. The file is hostile: nothing in it is followed, opened or run, and every list has a limit.

Beyond a limit the whole drawing is refused, because a report of half a drawing looks like a report of all of it.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace

from pados.packs.drawings import texts
from pados.packs.drawings.blocks import MODEL, PAPER, PICTURE
from pados.packs.drawings.entity import (
    MAX_POINTS,
    OUTLINES,
    Entity,
    Settings,
    Unusable,
    dimension_kind,
    leader_content,
    measured,
    old_polyline,
    outline,
    own_settings,
    style_settings,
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
from pados.packs.drawings.tags import BINARY, LARGEST, Tag, Value, tags, whole

MAX_ENTITIES, MAX_BLOCKS, MAX_LAYERS, MAX_TEXTS, MAX_DIMENSIONS = 500_000, 5_000, 5_000, 30_000, 10_000
MAX_PARTS, MAX_ATTRIBUTES, LISTED = 10_000, 200, 20
PICTURED = 200  # characters of the picture of one dimension
LEADERS = frozenset({"MULTILEADER", "MLEADER"})
DIMENSIONS = frozenset({"DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION"})
_PARTS_OF = frozenset({"VERTEX", "ATTRIB", "SEQEND"})
_VARIABLES = frozenset({b"$ACADVER", b"$DWGCODEPAGE", b"$INSUNITS", b"$MEASUREMENT", b"$EXTMIN", b"$EXTMAX", b"$ATTMODE"})
_READ_SECTIONS = frozenset({"HEADER", "TABLES", "BLOCKS", "ENTITIES"})


@dataclass(frozen=True, slots=True)
class Text:
    handle: str
    layer: str
    kind: str
    place: str
    tag: str
    text: str
    hidden: bool = False  # an attribute that the drawing keeps and does not show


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
    settings: Settings  # of its style and of itself, as the group codes say them
    picture: str


@dataclass(slots=True)
class Layer:
    name: str
    defined: bool = False
    shown: bool = True
    frozen: bool = False
    locked: bool = False
    plotted: bool = True
    frozen_new: bool = False  # in every new viewport


@dataclass(slots=True)
class Block:
    name: str
    base: tuple[float, float, float] = (0.0, 0.0, 0.0)
    external: bool = False
    path: str = ""


@dataclass(slots=True)
class Group:
    """The same block with the same attributes in the same place, however often it stands there."""

    references: int = 0
    handles: list[str] = field(default_factory=list)
    layers: Counter[str] = field(default_factory=Counter)  # layer -> how many


@dataclass(slots=True)
class Seen:
    count: int = 0
    handles: list[str] = field(default_factory=list)
    layers: Counter[str] = field(default_factory=Counter)
    places: Counter[str] = field(default_factory=Counter)

    def add(self, entity: Entity, layer: str, place: str = MODEL) -> None:
        self.count += 1
        if entity.handle and len(self.handles) < LISTED:
            self.handles.append(entity.handle)
        self.layers[layer] += 1
        self.places[place] += 1


Attribute = tuple[str, str, bool]  # tag, text, hidden
PartKey = tuple[str, str, tuple[Attribute, ...]]  # place, block, attributes


@dataclass(slots=True)
class Drawing:
    decoder: texts.Decoder
    binary: bool
    header: dict[bytes, list[Tag]] = field(default_factory=dict)
    layers: dict[str, Layer] = field(default_factory=dict)
    blocks: dict[str, Block] = field(default_factory=dict)
    variants: dict[str, str] = field(default_factory=dict)  # an unnamed variant of a dynamic block -> the block it is of
    styles: dict[str, Settings] = field(default_factory=dict)  # dimension style -> what it does to the number
    texts: list[Text] = field(default_factory=list)
    dimensions: list[Dimension] = field(default_factory=list)
    parts: dict[PartKey, Group] = field(default_factory=lambda: defaultdict(Group))
    leader_blocks: dict[PartKey, Group] = field(default_factory=lambda: defaultdict(Group))  # shown by leaders: no parts
    constants: dict[str, list[Attribute]] = field(default_factory=lambda: defaultdict(list))  # block -> the same in every copy
    inside: dict[str, Counter[tuple[str, str]]] = field(default_factory=lambda: defaultdict(Counter))  # place -> block, layer
    pictured: dict[str, str] = field(default_factory=dict)  # picture of a dimension -> the words in it
    shapes: dict[str, list[Shape]] = field(default_factory=lambda: defaultdict(list))
    counts: Counter[tuple[str, str, str]] = field(default_factory=Counter)  # place, layer, type
    unusable: Seen = field(default_factory=Seen)
    hidden: dict[tuple[str, str], Seen] = field(default_factory=lambda: defaultdict(Seen))  # type, name of the block
    proxies: int = 0
    clips: int = 0  # block references of which only a part is shown
    viewports: int = 0  # with layers that are frozen only there
    leaders: int = 0  # leaders whose content could not be read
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
        self.balloons: list[tuple[Entity, str, str]] = []  # leaders that show a block, with place and layer
        self.tags: dict[str, str] = {}  # handle of an attribute definition -> tag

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
        for entity, place, layer in self.balloons:
            self._balloon(entity, place, layer)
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
        self.drawing.clips += entity.kind == "SPATIAL_FILTER"

    # --- tables -------------------------------------------------------------------------------------------------------
    def _table(self, entity: Entity) -> None:
        name = self.name(entity.first.get(2))
        if not name:
            return
        if entity.kind == "LAYER":
            layer = self.layer(name)
            layer.defined, layer.shown = True, whole(entity.first.get(62), 7) >= 0
            layer.frozen, layer.frozen_new, layer.locked = entity.flag(70, 1), entity.flag(70, 2), entity.flag(70, 4)
            layer.plotted = whole(entity.first.get(290), 1) != 0
        elif entity.kind == "BLOCK_RECORD" and len(self.records) < 2 * MAX_BLOCKS:
            self.records[entity.handle] = name
            if name.upper().startswith("*U"):
                self._variant(name, entity)
        elif entity.kind == "DIMSTYLE":
            if len(self.drawing.styles) >= MAX_LAYERS:
                raise DrawingError("DRAWING_TOO_COMPLEX")
            self.drawing.styles[name.upper()] = style_settings(entity)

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

    def _where(self, entity: Entity) -> tuple[str, str]:
        layer = self.layer(self.name(entity.first.get(8)) or "0").name
        return PAPER if self.place == MODEL and entity.flag(67, 1) else self.place, layer

    def _seen(self, entity: Entity) -> tuple[str, str] | None:
        """Counts the entity and gives its place and layer; None when the drawing does not show it."""
        self.entities += 1
        if self.entities > MAX_ENTITIES:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        place, layer = self._where(entity)
        kind = entity.kind
        if entity.hidden:
            self.drawing.hidden[kind, self.name(entity.first.get(2)) if kind == "INSERT" else ""].add(entity, layer, place)
            return None
        if kind == "POLYLINE" and entity.flag(70, 16 | 64):
            kind = "POLYLINE_MESH"
        self.drawing.counts[place, layer, kind] += 1
        return place, layer

    def _entity(self, entity: Entity) -> None:
        at = None if entity.kind in {"SEQEND", "VERTEX"} else self._seen(entity)
        if at is None:
            return
        place, layer = at
        if entity.kind in DIMENSIONS:
            self._dimension(entity, place, layer)
        elif entity.kind in LEADERS:
            self._leader(entity, place, layer)
        elif entity.kind in {"TEXT", "ATTRIB", "ATTDEF", "MTEXT", "TOLERANCE"}:
            self._text(entity, place, layer)
        elif entity.kind in OUTLINES:
            self._path(entity, place, layer, lambda: outline(entity))
        elif entity.kind == "ACAD_TABLE":
            self._place_block(entity, place, layer, ())
        elif entity.kind == "VIEWPORT":
            self.drawing.viewports += 331 in entity.first or 341 in entity.first

    def _compound(self, members: list[Entity]) -> None:
        entity, rest = members[0], members[1:]
        at = self._seen(entity)
        attributes = [item for item in rest if item.kind == "ATTRIB"]
        if len(attributes) > MAX_ATTRIBUTES:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        shown = [item for item in attributes if at is not None and not item.hidden]
        for item in attributes:
            if item not in shown:
                place, layer = self._where(item)
                self.drawing.hidden["ATTRIB", ""].add(item, layer, place)
        if at is None:
            return
        place, layer = at
        if entity.kind == "POLYLINE":
            if not entity.flag(70, 16 | 64):
                vertices = [item for item in rest if item.kind == "VERTEX"]
                self._path(entity, place, layer, lambda: old_polyline(entity, vertices))
            return
        found = tuple(self._text(item, place, self._where(item)[1]) for item in shown)
        self._place_block(entity, place, layer, found)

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
        long = _long_text(entity.embedded) if kind in {"ATTRIB", "ATTDEF"} else b""
        if long or kind == "MTEXT":
            return texts.paragraph(self.drawing.decoder(long or _long_text(entity.tags)))
        raw = entity.first.get(1)
        return (texts.frame if kind == "TOLERANCE" else texts.line)(self.drawing.decoder(raw if isinstance(raw, bytes) else b""))

    def _text(self, entity: Entity, place: str, layer: str) -> Attribute:
        attribute = entity.kind in {"ATTRIB", "ATTDEF"}
        tag, hidden = self.name(entity.first.get(2)) if attribute else "", attribute and entity.flag(70, 1)
        shown = self._keep(Text(entity.handle, layer, entity.kind, place, tag, self._raw(entity), hidden))
        constant = entity.kind == "ATTDEF" and entity.flag(70, 2)
        if constant and place not in {MODEL, PAPER}:
            if len(self.drawing.constants[place]) >= MAX_ATTRIBUTES:
                raise DrawingError("DRAWING_TOO_COMPLEX")
            self.drawing.constants[place].append((tag, shown, hidden))
        if entity.kind == "ATTDEF" and entity.handle:
            self.tags[entity.handle] = tag
        if shown and not hidden and (constant or entity.kind in {"TEXT", "ATTRIB", "MTEXT"}):
            self._words(entity, place, layer, shown)
        return tag, shown, hidden

    def _cut(self, value: str) -> str:
        self.drawing.decoder.cut += len(value) > texts.MAX_TEXT
        return texts.cut(value)

    def _keep(self, item: Text) -> str:
        shown = self._cut(item.text)
        if item.place.startswith(PICTURE):
            # The words in the picture of a dimension are the number that the drawing shows. They stand with the dimension.
            known = self.drawing.pictured.get(item.place, "")
            self.drawing.pictured[item.place] = texts.cut(f"{known} {shown}".strip(), PICTURED)
        elif shown or item.tag:
            if len(self.drawing.texts) >= MAX_TEXTS:
                raise DrawingError("DRAWING_TOO_COMPLEX")
            self.drawing.texts.append(replace(item, text=shown))
        return shown

    def _leader(self, entity: Entity, place: str, layer: str) -> None:
        found = leader_content(entity)
        self.drawing.leaders += found.unread
        if found.text:
            self._keep(Text(entity.handle, layer, entity.kind, place, "", texts.paragraph(self.drawing.decoder(found.text))))
        if found.block or found.attributes:
            self.balloons.append((entity, place, layer))

    def _balloon(self, entity: Entity, place: str, layer: str) -> None:
        """A leader that ends in a block, often a balloon with the number of a part. It points at a part and is none, so it is
        in no quantity. The names of its block and attributes can stand anywhere in the file."""
        found = leader_content(entity)
        if len(found.attributes) > MAX_ATTRIBUTES:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        rows = []
        for definition, raw in found.attributes:
            tag = self.tags.get(definition, "")
            rows.append((tag, self._keep(Text(entity.handle, layer, entity.kind, place, tag, texts.line(self.drawing.decoder(raw)))), False))
        name = self.records.get(found.block, "").upper()
        if name:
            self._add(self.drawing.leader_blocks, entity, (place, name, tuple(rows)), layer, 1)
        else:
            self.drawing.leaders += bool(found.block)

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
    def _count(self, entity: Entity, place: str, layer: str, block: str, attributes: tuple[Attribute, ...], copies: int) -> None:
        if block:
            self.drawing.inside[place][block, layer] += copies
        if not place.startswith(PICTURE):
            self._add(self.drawing.parts, entity, (place, block, attributes), layer, copies)

    def _add(self, groups: dict[PartKey, Group], entity: Entity, key: PartKey, layer: str, copies: int) -> None:
        group = groups[key]
        if len(self.drawing.parts) + len(self.drawing.leader_blocks) > MAX_PARTS:
            raise DrawingError("DRAWING_TOO_COMPLEX")
        group.references += 1
        group.layers[layer] += copies
        if entity.handle and len(group.handles) < LISTED:
            group.handles.append(entity.handle)

    def _place_block(self, entity: Entity, place: str, layer: str, attributes: tuple[Attribute, ...]) -> None:
        block = self.name(entity.first.get(2)).upper()
        columns, rows = (max(1, whole(entity.first.get(code), 1)) for code in (70, 71)) if entity.kind == "INSERT" else (1, 1)
        if entity.kind == "INSERT":
            self._count(entity, place, layer, block, attributes, columns * rows)
        elif block:
            self.drawing.inside[place][block, layer] += 1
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
        override = " " if raw and not raw.strip() else "" if raw.strip() == "<>" else self._cut(texts.paragraph(raw))
        settings = {**drawing.styles.get(style.upper(), {}), **own_settings(entity)}
        picture = self.name(entity.first.get(2)).upper()
        drawing.dimensions.append(Dimension(entity.handle, layer, place, kind, value, origin, override, style, settings, picture))
        if picture.startswith(PICTURE):
            drawing.inside[place][picture, layer] += 1
            drawing.shapes[place].append(Placed(layer, picture, (IDENTITY,)))


def _long_text(tags: Sequence[Tag]) -> bytes:
    """A long text is cut into pieces of 250 bytes, which can cut a character of two bytes."""
    return b"".join(value for wanted in (3, 1) for code, value in tags if code == wanted and isinstance(value, bytes))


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
