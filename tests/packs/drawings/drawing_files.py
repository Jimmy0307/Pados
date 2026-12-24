# SPDX-License-Identifier: AGPL-3.0-only
"""Made-up DXF drawings, as text or binary, and hostile ones. Every drawing of the tests is built here."""
from __future__ import annotations

import struct
from collections.abc import Sequence

Tags = Sequence[tuple[int, object]]
BINARY_HEAD = b"AutoCAD Binary DXF\r\n\x1a\x00"


def _raw(value: object, page: str) -> bytes:
    return value if isinstance(value, bytes) else str(value).encode(page)


def text(tags: Tags, page: str = "utf-8", newline: bytes = b"\r\n") -> bytes:
    return b"".join(f"{code:3}".encode() + newline + _raw(value, page) + newline for code, value in tags)


def binary(tags: Tags, page: str = "utf-8", old: bool = False) -> bytes:
    """``old``: group codes of one byte, as before AutoCAD R13."""
    parts = [BINARY_HEAD]
    for code, value in tags:
        parts.append((bytes([code]) if code < 255 else b"\xff" + struct.pack("<H", code)) if old else struct.pack("<H", code))
        if 10 <= code < 60 or 110 <= code < 150 or 210 <= code < 240 or 1010 <= code < 1060:
            parts.append(struct.pack("<d", float(str(value))))
        elif 60 <= code < 80 or 170 <= code < 180 or 270 <= code < 290 or 1060 <= code < 1071:
            parts.append(struct.pack("<h", int(str(value))))
        elif 90 <= code < 100:
            parts.append(struct.pack("<i", int(str(value))))
        elif 290 <= code < 300:
            parts.append(struct.pack("<b", int(str(value))))
        else:
            parts.append(_raw(value, page) + b"\0")
    return b"".join(parts)


def section(name: str, tags: Tags) -> list[tuple[int, object]]:
    return [(0, "SECTION"), (2, name), *tags, (0, "ENDSEC")]


def header(version: str = "AC1032", **variables: Tags) -> list[tuple[int, object]]:
    rows: list[tuple[int, object]] = [(9, "$ACADVER"), (1, version)]
    for name, tags in variables.items():
        rows += [(9, f"${name}"), *tags]
    return section("HEADER", rows)


def layer(name: object, *more: tuple[int, object]) -> list[tuple[int, object]]:
    return [(0, "LAYER"), (5, "10"), (2, name), (70, 0), (62, 7), (6, "Continuous"), *more]


def dimension_style(name: str, *more: tuple[int, object]) -> list[tuple[int, object]]:
    return [(0, "DIMSTYLE"), (105, "11"), (2, name), (70, 0), *more]


def tables(*entries: Tags) -> list[tuple[int, object]]:
    return section("TABLES", [(0, "TABLE"), (2, "LAYER"), *(tag for entry in entries for tag in entry), (0, "ENDTAB")])


def entity(kind: str, handle: str, *tags: tuple[int, object], on: object = "0") -> list[tuple[int, object]]:
    return [(0, kind), (5, handle), (8, on), *tags]


def at(x: object, y: object, code: int = 10) -> list[tuple[int, object]]:
    return [(code, x), (code + 10, y), (code + 20, 0)]


def line(handle: str, x0: object, y0: object, x1: object, y1: object, on: object = "0") -> list[tuple[int, object]]:
    return entity("LINE", handle, *at(x0, y0), *at(x1, y1, 11), on=on)


def words(handle: str, value: object, on: object = "0", x: object = 0, y: object = 0) -> list[tuple[int, object]]:
    return entity("TEXT", handle, *at(x, y), (40, 2.5), (1, value), on=on)


def insert(handle: str, block: object, *more: tuple[int, object], x: object = 0, y: object = 0, on: object = "0",
           attributes: Sequence[tuple[str, object]] = (), flags: int = 0) -> list[tuple[int, object]]:
    found = entity("INSERT", handle, *([(66, 1)] if attributes else []), (2, block), *at(x, y), *more, on=on)
    for number, (tag, value) in enumerate(attributes):
        found += entity("ATTRIB", f"{handle}{number:X}", *at(x, y), (40, 2.5), (1, value), (2, tag), (70, flags), on=on)
    return [*found, *([(0, "SEQEND")] if attributes else [])]


def block(name: object, *contents: Tags, flags: int = 0, path: str = "", base: tuple[object, object] = (0, 0)) -> list[tuple[int, object]]:
    return [(0, "BLOCK"), (5, "20"), (8, "0"), (2, name), (70, flags), *at(*base), (1, path),
            *(tag for entity_tags in contents for tag in entity_tags), (0, "ENDBLK"), (5, "21"), (8, "0")]


def dimension(handle: str, kind: int, *more: tuple[int, object], on: object = "DIM") -> list[tuple[int, object]]:
    return entity("DIMENSION", handle, (3, "ISO"), (70, kind), *more, on=on)


def drawing(entities: Sequence[Tags] = (), blocks: Sequence[Tags] = (), head: Tags | None = None, table: Tags = (), end: bool = True) -> list[tuple[int, object]]:
    return [*(header() if head is None else head), *table, *section("BLOCKS", [tag for item in blocks for tag in item]),
            *section("ENTITIES", [tag for item in entities for tag in item]), *([(0, "EOF")] if end else [])]


def plate(**change: object) -> list[tuple[int, object]]:
    """A small part drawing: a plate with four bolts, a title block, two dimensions, a hatch, a solid and an xref."""
    bolts = str(change.get("bolts", "M8x20"))
    title = [("DRAWING_NO", str(change.get("number", "P-100"))), ("圖名", str(change.get("title", "底板")))]
    return drawing(
        [line("A1", 0, 0, 100, 0, "OUTLINE"), line("A2", 100, 0, 100, 50, "OUTLINE"),
         entity("CIRCLE", "A3", *at(50, 25), (40, 10), on="OUTLINE"),
         *(insert(f"B{n}", "BOLT", x=10 + 80 * (n % 2), y=10 + 30 * (n // 2), on="PARTS", attributes=[("SIZE", bolts), ("MATERIAL", "SUS304")]) for n in range(4)),
         insert("C1", "TITLE", x=60, y=-40, attributes=title),
         words("D1", str(change.get("note", "未注公差 %%p0.1")), "NOTES", 0, -10),
         dimension("E1", 32, (42, 100.0), (1, "")), dimension("E2", 35, (42, 20.0), (1, str(change.get("override", "%%c20 H7")))),
         entity("HATCH", "F1", (2, "ANSI31"), on="FILL"), entity("3DSOLID", "F2", (70, 1), on="FILL"), insert("F3", "SITE")],
        [block("BOLT", entity("CIRCLE", "20A", *at(0, 0), (40, 4))), block("TITLE", line("21A", 0, 0, 60, 0)),
         block("SITE", flags=4, path="site-plan.dwg")],
        header("AC1032", INSUNITS=[(70, 4)], MEASUREMENT=[(70, 1)], EXTMIN=[(10, 0), (20, -40)], EXTMAX=[(10, 120), (20, 50)]),
        tables(layer("OUTLINE"), layer("PARTS"), layer("NOTES"), layer("DIM"), layer("FILL"), layer("OLD", (290, 0)), dimension_style("ISO")))
