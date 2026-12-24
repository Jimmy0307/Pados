# SPDX-License-Identifier: AGPL-3.0-only
"""A drawing is a hostile file: every limit, broken files, and the contained process that reads them."""
from __future__ import annotations

import dataclasses
import json
import random
import time
from typing import Any

import pytest

from pados.packs.drawings import entity, preview, reader, tags, texts
from pados.packs.drawings.errors import CODES, DrawingError
from pados.packs.drawings.facts import read_drawing
from pados.packs.drawings.passages import read_document
from pados.project_knowledge import extraction
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.extraction import extract
from pados.project_knowledge.formats import check_content, format_of
from pados.project_knowledge.tools import OcrSettings
from tests.packs.drawings import drawing_files as dxf


def _read(entities: Any = (), blocks: Any = (), **more: Any) -> dict[str, Any]:
    return read_drawing(dxf.text(dxf.drawing(entities, blocks, **more)))


def _code(data: bytes) -> str:
    with pytest.raises(DrawingError) as refused:
        read_drawing(data)
    return refused.value.code


# --- blocks inside blocks ---------------------------------------------------------------------------------------------
def test_a_block_that_contains_itself_is_named_and_not_counted() -> None:
    loop = [dxf.block("A", dxf.insert("1", "B"), dxf.insert("2", "BOLT")), dxf.block("B", dxf.insert("3", "A")), dxf.block("BOLT"),
            dxf.block("SELF", dxf.insert("4", "self"))]
    record = _read([dxf.insert("5", "A"), dxf.insert("6", "BOLT"), dxf.line("7", 0, 0, 5, 5)], loop)
    found = {item["name"]: (item["endless"], item["model"]) for item in record["blocks"]}
    assert found == {"A": (True, None), "B": (True, None), "BOLT": (False, None), "SELF": (True, None)}
    assert record["notices"]["BLOCKS_ENDLESS"] == ["A", "B", "SELF"] and record["preview"]["whole"] is False
    assert record["extents"]["calculated"] == [0, 0, 5, 5]


def test_blocks_that_double_sixty_times_end_quickly() -> None:
    blocks = [dxf.block(f"N{n}", dxf.insert(f"{n}A", f"N{n + 1}"), dxf.insert(f"{n}B", f"N{n + 1}", x=1)) for n in range(60)]
    started = time.monotonic()
    record = _read([dxf.insert("1", "N0")], [*blocks, dxf.block("N60", dxf.line("2", 0, 0, 1, 1))])
    assert time.monotonic() - started < 20
    assert next(item for item in record["blocks"] if item["name"] == "N60")["model"] == 10**12
    assert record["preview_reason"] == "TOO_MUCH" and record["extents"]["reason"] == "TOO_MUCH"


def test_very_deep_nesting_needs_no_stack() -> None:
    blocks = [dxf.block(f"N{n}", dxf.insert(f"{n}A", f"N{n + 1}")) for n in range(4000)]
    record = _read([dxf.insert("1", "N0"), dxf.line("3", 0, 0, 1, 1)], [*blocks, dxf.block("N4000", dxf.line("2", 0, 0, 9, 9))])
    assert next(item for item in record["blocks"] if item["name"] == "N4000")["model"] == 1
    assert record["preview"]["too_deep"] is True and record["preview"]["whole"] is False


def test_a_huge_array_is_counted_and_only_its_corners_are_kept() -> None:
    record = _read([dxf.insert("1", "BOLT", (70, 32767), (71, 32767), (44, 1), (45, 1))], [dxf.block("BOLT", dxf.line("2", 0, 0, 1, 1))])
    assert record["blocks"][0]["model"] == 32767**2 and record["preview"]["whole"] is False
    assert record["extents"]["calculated"] == [0, 0, 32767, 32767]


# --- numbers ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ["nan", "inf", "-1e999", "1e300", "1e16", "", "abc"])
def test_a_coordinate_that_is_no_usable_number_is_counted_and_left_out(bad: str) -> None:
    record = _read([dxf.line("1", 0, 0, 10, 10), dxf.line("2", bad, 0, 5, 5), dxf.words("3", "還在", x=bad),
                    dxf.entity("LWPOLYLINE", "4", (10, 0), (20, bad), (10, 1), (20, 1)), dxf.insert("5", "B", (41, bad))],
                   [dxf.block("B", dxf.line("6", 0, 0, 1, 1))])
    assert record["extents"]["calculated"] == [0, 0, 10, 10] and record["notices"]["COORDINATES_NOT_USABLE"] == 4
    assert record["notices"]["COORDINATES_NOT_USABLE_AT"] == ["2", "3", "4", "5"] and record["texts"][0][5] == "還在"
    json.dumps(record, allow_nan=False)


def test_scales_that_multiply_beyond_every_range_do_not_reach_the_record() -> None:
    blocks = [dxf.block(f"S{n}", dxf.insert(f"{n}", f"S{n + 1}", (41, 1e14), (42, 1e14))) for n in range(28)]
    record = _read([dxf.insert("1", "S0"), dxf.line("2", 0, 0, 1, 0)], [*blocks, dxf.block("S28", dxf.line("3", 1, 1, 2, 2), dxf.words("4", "x"))])
    json.dumps(record, allow_nan=False)
    assert record["notices"]["COORDINATES_NOT_USABLE"] >= 1


@pytest.mark.parametrize("size", [0, 1e-300, 1e-12, 1e15])
def test_a_drawing_of_any_size_fits_the_grid(size: float) -> None:
    made = _read([dxf.line("1", 0, 0, size, size), dxf.words("2", "A")])["preview"]
    assert all(0 <= value <= preview.GRID for line in made["lines"] for value in line) and max(made["size"]) <= preview.GRID


def test_a_spline_with_senseless_numbers_falls_back_to_its_points() -> None:
    knots = [(40, value) for value in (5, 4, 3, 2)]
    record = _read([dxf.entity("SPLINE", "1", (71, 30000), *knots, *dxf.at(0, 0), *dxf.at(3, 4))])
    assert record["extents"]["calculated"] == [0, 0, 3, 4]


# --- limits -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("where", "name", "entities", "blocks"), [
    (reader, "MAX_ENTITIES", [dxf.line("1", 0, 0, 1, 1)] * 6, []), (reader, "MAX_TEXTS", [dxf.words("1", "a")] * 6, []),
    (reader, "MAX_LAYERS", [dxf.line("1", 0, 0, 1, 1, f"L{n}") for n in range(6)], []), (reader, "MAX_BLOCKS", [], [dxf.block(f"B{n}") for n in range(6)]),
    (reader, "MAX_DIMENSIONS", [dxf.dimension("1", 32)] * 6, []), (reader, "MAX_PARTS", [dxf.insert("1", f"B{n}") for n in range(6)], []),
    (reader, "MAX_ATTRIBUTES", [dxf.insert("1", "B", attributes=[("T", "x")] * 6)], []), (reader, "MAX_POINTS", [dxf.line("1", 0, 0, 1, 1)] * 6, []),
    (tags, "MAX_TAGS", [dxf.line("1", 0, 0, 1, 1)], [])], ids=lambda value: value if isinstance(value, str) else "")
def test_beyond_a_limit_the_whole_drawing_is_refused(monkeypatch: pytest.MonkeyPatch, where: Any, name: str, entities: Any, blocks: Any) -> None:
    made = dxf.drawing(entities, blocks)
    monkeypatch.setattr(where, name, 5)
    assert (_code(dxf.text(made)), _code(dxf.binary(made)) if name == "MAX_TAGS" else "DRAWING_TOO_COMPLEX") == ("DRAWING_TOO_COMPLEX",) * 2


def test_the_size_of_the_file_and_of_the_record_have_a_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from pados.packs.drawings import facts

    data = dxf.text(dxf.plate())
    whole = facts._size({key: value for key, value in read_drawing(data).items() if key != "texts"}, [])
    monkeypatch.setattr(facts, "MAX_RECORD", whole - 50)
    assert read_drawing(data)["preview_reason"] == "TOO_MUCH"
    monkeypatch.setattr(facts, "MAX_RECORD", 100)
    assert _code(data) == "DRAWING_TOO_COMPLEX"
    monkeypatch.setattr(facts, "MAX_BYTES", 100)
    assert _code(data) == "DRAWING_TOO_LARGE"


def test_a_very_long_text_is_cut_and_counted() -> None:
    record = _read([dxf.words("1", "長" * 30_000)])
    assert len(record["texts"][0][5]) == texts.MAX_TEXT and record["notices"]["TEXT_CUT"] == 1


def test_the_formatting_codes_of_a_text_take_linear_time() -> None:
    started = time.monotonic()
    for raw in ("\\H" * 200_000, "{" * 400_000, "\\S" * 200_000 + ";", "%%" * 200_000, "\\S" + "1" * 400_000, "{\\Fgdt;" * 60_000):
        texts.frame(raw)
        texts.line(raw)
    assert time.monotonic() - started < 20


# --- broken files -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("data", "code"), [
    (b"", "DRAWING_DAMAGED"), (b"hello\nworld\n", "DRAWING_DAMAGED"), (dxf.text(dxf.header()), "DRAWING_DAMAGED"),
    (dxf.text(dxf.section("OBJECTS", [(0, "LAYOUT")])), "DRAWING_DAMAGED"), (b"  0\nSECTION\n  2\nENTITIES\nx\ny\n", "DRAWING_DAMAGED"),
    (b"AC1032\0\0\0\0", "DRAWING_FORMAT_NOT_READ"), (b"\0" * 64, "DRAWING_FORMAT_NOT_READ"), (dxf.BINARY_HEAD, "DRAWING_DAMAGED"),
], ids=["empty", "words", "header-only", "objects-only", "no-code", "dwg", "zeros", "binary-head"])
def test_a_file_that_is_no_drawing_is_refused(data: bytes, code: str) -> None:
    assert _code(data) == code


def test_a_drawing_without_header_tables_and_blocks_is_read() -> None:
    record = read_drawing(dxf.text([*dxf.section("ENTITIES", dxf.words("1", "only")), (0, "EOF")]))
    assert record["texts"][0][5] == "only" and record["format"]["version"] == "" and record["units"]["code"] is None
    assert record["layers"][0]["defined"] is False


def test_a_drawing_that_was_cut_off_says_so() -> None:
    data = dxf.text(dxf.drawing([dxf.words("1", "kept"), dxf.line("2", 0, 0, 1, 1)]))
    for part in (data[:-30], data[:data.index(b"LINE")]):
        assert read_drawing(part)["notices"]["END_MISSING"] is True


def test_random_damage_ends_in_a_record_or_a_closed_code() -> None:
    chance = random.Random(7)
    originals = [dxf.text(dxf.plate()), dxf.binary(dxf.plate()), dxf.binary(dxf.plate(), old=True)]
    for _ in range(600):
        data = bytearray(chance.choice(originals))
        for _ in range(chance.randint(1, 12)):
            place = chance.randrange(len(data))
            data[place:place + chance.randint(0, 3)] = bytes(chance.randrange(256) for _ in range(chance.randint(0, 3)))
        try:
            json.dumps(read_document(bytes(data)), allow_nan=False)
        except DrawingError as exc:
            assert exc.code in CODES


def test_names_and_handles_from_the_file_can_not_break_a_report_or_the_database() -> None:
    record = _read([dxf.words("zz\x01", "a\x02b\x1b[31m\x07", "L\x02\u2028x")])
    assert record["texts"][0][:2] == ["", "L \u2028x"] and record["texts"][0][5] == "a b [31m"


# --- the contained process --------------------------------------------------------------------------------------------
def _refused(data: bytes, name: str = "a.dxf") -> str:
    with pytest.raises(KnowledgeError) as refused:
        extract(format_of(name), data, OcrSettings())
    return refused.value.code


def test_the_contained_process_reads_a_drawing_and_answers_with_closed_codes() -> None:
    found = extract(format_of("板.DXF"), dxf.text(dxf.plate()), OcrSettings())
    assert found.warnings == ("NOT_READ:external_references", "NOT_READ:solids")
    assert found.units[0].source["drawing"]["schema"] == "pados.drawing/v1" and all(unit.source is not None for unit in found.units)
    assert _refused(b"nothing") == "KNOWLEDGE_FILE_MALFORMED"
    assert _refused(dxf.text(dxf.drawing())) == "KNOWLEDGE_NO_TEXT"
    assert _refused(dxf.text(dxf.drawing([dxf.words("1", "a")] * (reader.MAX_TEXTS + 1)))) == "KNOWLEDGE_DRAWING_TOO_COMPLEX"


def test_a_drawing_over_its_time_or_memory_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = dxf.text(dxf.line("1", 0, 0, 1, 1))
    big = dxf.text(dxf.drawing(end=False)[:-1]) + lines * 250_000
    slow = dataclasses.replace(extraction.BUDGET, wall_seconds=1.0)
    monkeypatch.setattr(extraction, "BUDGET", slow)
    assert _refused(big) == "KNOWLEDGE_PARSE_TIMEOUT"
    small = dataclasses.replace(extraction.BUDGET, wall_seconds=60.0, memory_bytes=96 * extraction.MIB)
    monkeypatch.setattr(extraction, "BUDGET", small)
    assert _refused(big) in {"KNOWLEDGE_PARSE_RESOURCE_LIMIT", "KNOWLEDGE_PROCESSING_FAILED"}


@pytest.mark.parametrize(("name", "code"), [("a.dwg", "KNOWLEDGE_DWG_NOT_READ"), ("A.DWT", "KNOWLEDGE_DWG_NOT_READ"), ("a.step", "KNOWLEDGE_STEP_NOT_READ"),
                                            ("a.STP", "KNOWLEDGE_STEP_NOT_READ"), ("a.iges", "KNOWLEDGE_FORMAT_UNSUPPORTED")])
def test_drawings_that_can_not_be_read_are_refused_by_name(name: str, code: str) -> None:
    with pytest.raises(KnowledgeError, match=f"^{code}$"):
        format_of(name)


def test_a_dwg_with_the_name_of_a_dxf_is_refused_as_a_dwg() -> None:
    with pytest.raises(KnowledgeError, match="^KNOWLEDGE_DWG_NOT_READ$"):
        check_content(format_of("a.dxf"), b"AC1032\0\0")
    check_content(format_of("a.dxf"), dxf.text(dxf.plate())[:64])
    check_content(format_of("a.dxf"), dxf.binary(dxf.plate())[:64])


def test_the_shared_limit_of_points_is_one_number() -> None:
    assert reader.MAX_POINTS == entity.MAX_POINTS
