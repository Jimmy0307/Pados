# SPDX-License-Identifier: AGPL-3.0-only
"""What the reader says about ordinary drawings: values that were worked out by hand, in both spellings of DXF."""
from __future__ import annotations

import math
from typing import Any

import pytest

from pados.packs.drawings.facts import read_drawing
from tests.packs.drawings import drawing_files as dxf


def _read(entities: Any = (), blocks: Any = (), **more: Any) -> dict[str, Any]:
    return read_drawing(dxf.text(dxf.drawing(entities, blocks, **more)))


def _block(record: dict[str, Any], name: str) -> dict[str, Any]:
    return next(item for item in record["blocks"] if item["name"] == name)


def test_a_part_drawing_gives_layers_blocks_texts_dimensions_and_what_was_not_read() -> None:
    record = read_drawing(dxf.text(dxf.plate()))
    assert record["format"] == {"version": "AC1032", "release": "2018", "binary": False, "code_page": "", "encoding": "utf-8"}
    assert record["units"] == {"code": 4, "system": 1}
    assert record["extents"] == {"stated": [0, -40, 120, 50], "calculated": [0, -40, 120, 50], "reason": ""}
    layers = {item["name"]: item for item in record["layers"]}
    assert layers["OUTLINE"]["model"] == 3 and layers["OLD"]["plotted"] is False and layers["OLD"]["model"] == 0
    assert (_block(record, "BOLT")["placed"], _block(record, "BOLT")["model"]) == (4, 4)
    assert _block(record, "SITE") | {"path": "site-plan.dwg", "external": True} == _block(record, "SITE")
    assert ["D1", "NOTES", "TEXT", "MODEL", "", "未注公差 ±0.1", ""] in record["texts"]
    assert ["C11", "0", "ATTRIB", "MODEL", "圖名", "底板", ""] in record["texts"]
    assert record["dimensions"] == [["E1", "DIM", "MODEL", "LINEAR", 100.0, "STORED", "", "ISO", None, [], ""],
                                    ["E2", "DIM", "MODEL", "DIAMETER", 20.0, "STORED", "Ø20 H7", "ISO", None, [], ""]]
    assert [(item["type"], item["why"], item["count"], item["layers"]) for item in record["not_read"]] == [
        ("3DSOLID", "SOLID", 1, ["FILL"]), ("HATCH", "FILL", 1, ["FILL"])]
    assert record["notices"] == {} and len(record["preview"]["lines"]) == 8


@pytest.mark.parametrize("data", [dxf.binary(dxf.plate()), dxf.binary(dxf.plate(), old=True), dxf.text(dxf.plate(), newline=b"\n"),
                                  dxf.text(dxf.plate(), newline=b"\r"), b"\xef\xbb\xbf" + dxf.text([(999, "a remark"), *dxf.plate()])],
                         ids=["binary", "old-binary", "unix", "old-mac", "bom-and-remark"])
def test_every_spelling_of_the_same_drawing_reads_the_same(data: bytes) -> None:
    expected, found = read_drawing(dxf.text(dxf.plate())), read_drawing(data)
    assert {**found, "format": 0} == {**expected, "format": 0}


def test_blocks_in_blocks_are_counted_as_they_really_stand() -> None:
    bolt = dxf.block("BOLT", dxf.line("1", 0, 0, 1, 0))
    flange = dxf.block("FLANGE", dxf.insert("2", "BOLT"), dxf.insert("3", "bolt", (70, 3), (71, 2), (44, 5), (45, 5)))
    record = _read([dxf.insert("4", "FLANGE"), dxf.insert("5", "FLANGE", x=100), dxf.insert("6", "BOLT"), dxf.insert("7", "FLANGE", (67, 1))],
                   [flange, bolt, dxf.block("SPARE")])
    assert (_block(record, "BOLT")["placed"], _block(record, "BOLT")["model"], _block(record, "BOLT")["paper"]) == (8, 15, 7)
    assert (_block(record, "FLANGE")["model"], _block(record, "FLANGE")["paper"], _block(record, "SPARE")["placed"]) == (2, 1, 0)
    inside = [part for part in record["parts"] if part["place"] == "BLOCK FLANGE"]
    assert [(part["count"], part["references"], part["model"], part["paper"]) for part in inside] == [(7, 2, 14, 7)]


def test_a_placed_block_is_moved_turned_scaled_and_mirrored() -> None:
    arm = dxf.block("ARM", dxf.line("1", 1, 1, 11, 1), base=(1, 1))
    turned = _read([dxf.insert("2", "ARM", (41, 2), (50, 90), x=100, y=50)], [arm])["extents"]["calculated"]
    assert turned == pytest.approx([100, 50, 100, 70])
    mirrored = _read([dxf.insert("2", "ARM", (210, 0), (220, 0), (230, -1), x=100, y=50)], [arm])["extents"]["calculated"]
    assert mirrored == pytest.approx([-110, 50, -100, 50])


@pytest.mark.parametrize(("shape", "box"), [
    (dxf.entity("ARC", "1", *dxf.at(0, 0), (40, 10), (50, 45), (51, 135)), [-math.sqrt(50), math.sqrt(50), math.sqrt(50), 10]),
    (dxf.entity("ARC", "1", *dxf.at(0, 0), (40, 10), (50, 270), (51, 90)), [0, -10, 10, 10]),
    (dxf.entity("LWPOLYLINE", "1", (90, 2), (70, 0), (10, 0), (20, 0), (42, 1), (10, 10), (20, 0)), [0, -5, 10, 0]),
    (dxf.entity("LWPOLYLINE", "1", (90, 2), (70, 0), (10, 0), (20, 0), (42, -1), (10, 10), (20, 0)), [0, 0, 10, 5]),
    (dxf.entity("ELLIPSE", "1", *dxf.at(5, 5), *dxf.at(4, 0, 11), (40, 0.5), (41, 0), (42, math.tau)), [1, 3, 9, 7]),
    (dxf.entity("SPLINE", "1", (71, 1), (40, 0), (40, 0), (40, 1), (40, 1), *dxf.at(0, 0), *dxf.at(8, 6)), [0, 0, 8, 6]),
    (dxf.entity("SOLID", "1", *dxf.at(0, 0), *dxf.at(4, 0, 11), *dxf.at(0, 3, 12), *dxf.at(4, 3, 13)), [0, 0, 4, 3]),
], ids=["arc", "arc-over-zero", "bulge", "bulge-back", "ellipse", "spline", "solid"])
def test_curves_have_exact_extents(shape: dxf.Tags, box: list[float]) -> None:
    assert _read([shape])["extents"]["calculated"] == pytest.approx(box, abs=1e-9)


def test_an_old_polyline_takes_its_vertices_and_a_mesh_is_not_read() -> None:
    def vertices(*points: tuple[int, int]) -> list[tuple[int, object]]:
        return [tag for n, point in enumerate(points) for tag in dxf.entity("VERTEX", f"9{n}", *dxf.at(*point))] + [(0, "SEQEND")]

    record = _read([[*dxf.entity("POLYLINE", "1", (66, 1), (70, 1)), *vertices((0, 0), (10, 0), (10, 7))],
                    [*dxf.entity("POLYLINE", "2", (66, 1), (70, 64)), *vertices((0, 0), (99, 99))]])
    assert record["extents"]["calculated"] == [0, 0, 10, 7]
    assert [(item["type"], item["why"]) for item in record["not_read"]] == [("POLYLINE_MESH", "SOLID")]
    assert [item["type"] for item in record["entities"]] == ["POLYLINE", "POLYLINE_MESH"]


@pytest.mark.parametrize(("tags", "expected"), [
    ([(70, 32), (50, 0), *dxf.at(0, 0, 13), *dxf.at(30, 4, 14)], (30.0, "CALCULATED")),
    ([(70, 33), *dxf.at(0, 0, 13), *dxf.at(30, 40, 14)], (50.0, "CALCULATED")),
    ([(70, 36), *dxf.at(0, 0), *dxf.at(3, 4, 15)], (5.0, "CALCULATED")),
    ([(70, 34), (42, math.pi / 4)], (45.0, "STORED")),
    ([(70, 34)], (None, "MISSING")),
    ([(70, 32), (42, "nan")], (None, "MISSING")),
    ([(70, 38 + 64), *dxf.at(2, 1), *dxf.at(12, 3, 13)], (10.0, "CALCULATED")),
], ids=["linear", "aligned", "radius", "angle", "no-angle", "not-a-number", "ordinate"])
def test_a_measured_value_is_stored_or_calculated_and_says_which(tags: dxf.Tags, expected: tuple[float | None, str]) -> None:
    row = _read([dxf.entity("DIMENSION", "1", *tags)])["dimensions"][0]
    assert (pytest.approx(row[4]) if row[4] is not None else None, row[5]) == expected


def test_overridden_blank_and_scaled_dimensions_are_told_apart() -> None:
    styles = dxf.section("TABLES", [(0, "TABLE"), (2, "DIMSTYLE"), (0, "DIMSTYLE"), (105, "30"), (2, "ISO"), (144, 25.4), (0, "ENDTAB")])
    own = [(1001, "ACAD"), (1000, "DSTYLE"), (1002, "{"), (1070, 144), (1040, 2.0), (1002, "}")]
    record = _read([dxf.dimension("1", 32, (42, 5), (1, "<>")), dxf.dimension("2", 32, (42, 5), (1, " ")),
                    dxf.dimension("3", 32, (42, 5), (1, "\\A1;{\\fArial;<>} \\S+0.1^-0.2;"), *own)], table=styles)
    assert [(row[6], row[8]) for row in record["dimensions"]] == [("", 25.4), (" ", 25.4), ("<> +0.1/-0.2", 2.0)]


def test_what_only_draws_a_dimension_is_drawn_but_not_listed() -> None:
    picture = dxf.block("*D1", dxf.line("1", 0, 0, 40, 0), dxf.words("2", "40"), dxf.insert("3", "_OBLIQUE", x=40))
    record = _read([dxf.dimension("4", 32, (42, 40), (2, "*D1"))], [picture, dxf.block("_OBLIQUE", dxf.line("5", -1, -1, 1, 1))])
    assert record["texts"] == [] and record["blocks"] == [] and record["parts"] == [] and record["dimensions"][0][10] == "40"
    assert record["extents"]["calculated"] == [0, -1, 41, 1]


def test_a_variant_of_a_dynamic_block_counts_for_its_block() -> None:
    def named(handle: str, name: str, *more: tuple[int, object]) -> list[tuple[int, object]]:
        return [(0, "BLOCK_RECORD"), (5, handle), (2, name), *more]

    records = dxf.section("TABLES", [(0, "TABLE"), (2, "BLOCK_RECORD"), *named("1F", "DOOR"),
                                     *named("2F", "*U7", (1001, "AcDbBlockRepBTag"), (1070, 1), (1005, "1f")), (0, "ENDTAB")])
    record = _read([dxf.insert("1", "DOOR"), dxf.insert("2", "*U7"), dxf.insert("3", "*U7"),
                    dxf.insert("4", "*U7", (60, 1)), dxf.insert("5", "door", (60, 1), (67, 1))], [dxf.block("DOOR"), dxf.block("*U7")], table=records)
    assert [(item["name"], item["variants"], item["model"]) for item in record["blocks"]] == [("DOOR", 1, 3)]
    assert [(item["block"], item["count"], item["places"]) for item in record["hidden"]] == [("DOOR", 2, ["MODEL", "PAPER"])]


def test_hidden_layers_count_for_the_extents_and_are_not_drawn() -> None:
    table = dxf.tables(dxf.layer("OFF")[:-2] + [(62, -7)], [*dxf.layer("COLD")[:3], (70, 1)])
    record = _read([dxf.line("1", 0, 0, 10, 0), dxf.line("2", 0, 0, 0, 99, "OFF"), dxf.line("3", 0, 0, 0, 50, "cold")], table=table)
    assert record["extents"]["calculated"] == [0, 0, 10, 99] and record["preview"]["lines"] == [[0, 0, 10000, 0]]
    assert {item["name"]: (item["shown"], item["frozen"]) for item in record["layers"]}["COLD"] == (True, True)


@pytest.mark.parametrize(("head", "units"), [
    (dxf.header(), {"code": None, "system": None}), (dxf.header(INSUNITS=[(70, 0)]), {"code": 0, "system": None}),
    (dxf.header(INSUNITS=[(70, "x")], MEASUREMENT=[(70, 0)]), {"code": -1, "system": 0})], ids=["not-stated", "unitless", "nonsense"])
def test_units_that_are_not_stated_are_not_guessed(head: dxf.Tags, units: dict[str, Any]) -> None:
    assert _read([dxf.line("1", 0, 0, 1, 1)], head=head)["units"] == units


def test_paper_space_is_shown_when_model_space_is_empty_and_an_unset_extent_says_nothing() -> None:
    head = dxf.header(EXTMIN=[(10, 1e20), (20, 1e20)], EXTMAX=[(10, -1e20), (20, -1e20)])
    record = _read([[*dxf.line("1", 0, 0, 8, 4), (67, 1)]], head=head)
    assert record["preview"]["place"] == "PAPER" and record["extents"] == {"stated": None, "calculated": None, "reason": "NOTHING_TO_DRAW"}
