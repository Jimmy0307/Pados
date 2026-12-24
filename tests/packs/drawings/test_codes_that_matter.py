# SPDX-License-Identifier: AGPL-3.0-only
"""Every group code of DXF that decides what is seen, how many there are or which number is shown: either the report changes
with it, or the report names it among what PADOS does not read or evaluate. The list follows the DXF reference."""
from __future__ import annotations

import re
from typing import Any

import pytest

from pados.packs.drawings.words import WORDS
from pados.work_kinds.contract import ToolResult
from tests.packs.drawings import drawing_files as dxf
from tests.packs.drawings.test_drawing_kinds import _report

Tags = list[tuple[int, object]]
BLOCKS = [dxf.block("BOLT", dxf.line("71", 0, 0, 1, 1)), dxf.block("NUT", dxf.line("72", 0, 0, 1, 1)), dxf.block("*D1", dxf.words("73", "254"))]
RECORDS = [(0, "BLOCK_RECORD"), (5, "1F"), (2, "BOLT"), (0, "BLOCK_RECORD"), (5, "2F"), (2, "NUT")]
SIZE = dxf.at(0, 0, 13) + dxf.at(3, 4, 14)
LEADER: Tags = [(300, "CONTEXT_DATA{"), (296, 1), (341, "1F"), (301, "}"), (172, 1), (344, "1F")]


def _drawing(entity: Tags | None = None, table: Tags | None = None, block: Tags | None = None, head: dict[str, Tags] | None = None, objects: Tags | None = None) -> Any:
    tables = dxf.section("TABLES", [(0, "TABLE"), (2, "LAYER"), *(table or []), *RECORDS, (0, "ENDTAB")])
    made = dxf.drawing([entity] if entity else [], [*BLOCKS, *([block] if block else [])], dxf.header(**(head or {})), tables, end=False)
    return [*made, *dxf.section("OBJECTS", objects or []), (0, "EOF")]


def _said(made: ToolResult) -> dict[str, str]:
    """The files without the SHA-256 of the drawing, which always differs."""
    return {name: re.sub(r"[0-9a-f]{64}", "", data.decode("utf-8-sig")) for name, data in made.files.items() if name != "result.json"}


def _entity(kind: str, base: Tags, *codes: tuple[int, object]) -> list[Any]:
    """One case for each code: the entity without it and with it."""
    def with_code(code: int, value: object) -> Tags:
        return dxf.entity(kind, "1", *([] if code == 8 else [(code, value)]), *(tag for tag in base if tag[0] != code), on=value if code == 8 else "0")

    return [pytest.param({"entity": dxf.entity(kind, "1", *base)}, {"entity": with_code(code, value)}, id=f"{kind}-{code}={value}") for code, value in codes]


def _own_style(code: int, value: object, extra: tuple[int, object] | None = None) -> Tags:
    """The same setting in the extended data of one dimension."""
    def pair(item: tuple[int, object]) -> Tags:
        return [(1070, item[0]), (1040 if isinstance(item[1], float) else 1000 if isinstance(item[1], str) else 1070, item[1])]

    return [(1001, "ACAD"), (1000, "DSTYLE"), (1002, "{"), *(pair(extra) if extra else []), *pair((code, value)), (1002, "}")]


# (code, value, what has to be set as well before it means something)
STYLE: list[tuple[int, object, tuple[int, object] | None]] = [
    (3, "<> mm", None), (4, "[<>]", (170, 1)), (45, 0.5, None), (47, 0.1, (71, 1)), (48, 0.2, (71, 1)), (71, 1, None), (72, 1, None), (143, 25.4, (170, 1)), (144, 25.4, None), (170, 1, None)]


def _styles() -> list[Any]:
    found = []
    size = dxf.entity("DIMENSION", "1", (3, "ISO"), (70, 32), (42, 10))
    for code, value, extra in STYLE:
        plain = [extra] if extra else []
        found.append(pytest.param({"entity": size, "table": dxf.dimension_style("ISO", *plain)}, {"entity": size, "table": dxf.dimension_style("ISO", *plain, (code, value))}, id=f"DIMSTYLE-{code}"))
        found.append(pytest.param({"entity": [*size, *(_own_style(*extra) if extra else [])], "table": dxf.dimension_style("ISO")},
                                  {"entity": [*size, *_own_style(code, value, extra)], "table": dxf.dimension_style("ISO")}, id=f"DSTYLE-{code}"))
    return found


VISIBLE = [case for kind, base in (("LINE", dxf.at(0, 0) + dxf.at(1, 1, 11)), ("CIRCLE", [*dxf.at(0, 0), (40, 1)]), ("TEXT", [*dxf.at(0, 0), (40, 2), (1, "a")]),
                                   ("MTEXT", [*dxf.at(0, 0), (40, 2), (1, "a")]), ("INSERT", [(2, "BOLT"), *dxf.at(0, 0)]), ("DIMENSION", [(70, 32), (42, 5)]),
                                   ("ACAD_TABLE", [(2, "BOLT"), *dxf.at(0, 0)]), ("MULTILEADER", LEADER), ("HATCH", []), ("3DSOLID", []), ("TOLERANCE", [(1, "a")]),
                                   ("ATTDEF", [*dxf.at(0, 0), (1, "a"), (2, "T")]), ("POLYLINE", []), ("LWPOLYLINE", [(10, 0), (20, 0)]), ("UNKNOWN_THING", []))
           for case in _entity(kind, base, (60, 1), (67, 1), (8, "OTHER"))]
LAYER = [pytest.param({"entity": dxf.insert("1", "BOLT", on="L"), "table": dxf.layer("L")[:3]}, {"entity": dxf.insert("1", "BOLT", on="L"), "table": [*dxf.layer("L")[:3], code]},
                      id=f"LAYER-{code[0]}={code[1]}") for code in ((62, -7), (70, 1), (70, 2), (70, 4), (290, 0))]
NUMBERS = [
    *_entity("INSERT", [(2, "BOLT"), *dxf.at(0, 0)], (2, "NUT"), (70, 3), (71, 2)),
    *_entity("DIMENSION", [(70, 32), *SIZE], (1, "40"), (2, "*D1"), (3, "ISO"), (42, 7), (70, 33), (50, 90)),
    *_entity("DIMENSION", [(70, 33), *SIZE], (13, 1), (23, 1), (33, 1), (14, 9), (24, 9), (34, 9)), *_entity("DIMENSION", [(70, 38), *dxf.at(3, 4, 13), *dxf.at(0, 0)], (70, 38 + 64), (20, 9)), *_entity("DIMENSION", [(70, 38 + 64), *dxf.at(3, 4, 13), *dxf.at(0, 0)], (10, 8)),
    *_entity("DIMENSION", [(70, 36), *dxf.at(0, 0), *dxf.at(5, 0, 15)], (15, 9), (25, 9), (35, 9), (10, 9)),
    *_entity("MTEXT", [*dxf.at(0, 0), (1, "b")], (1, "c"), (3, "a")), *_entity("TEXT", [*dxf.at(0, 0), (1, "b")], (1, "c")), *_entity("TOLERANCE", [(1, "b")], (1, "c")),
    *_entity("ACAD_TABLE", [(2, "BOLT"), *dxf.at(0, 0)], (2, "NUT")), *_entity("MULTILEADER", [], (304, "note")), *_entity("MULTILEADER", LEADER, (302, "7"), (172, 3)), *_entity("MULTILEADER", [tag for tag in LEADER if tag[0] != 341], (344, "2F")),
    pytest.param({"entity": dxf.entity("MULTILEADER", "1", *LEADER)}, {"entity": dxf.entity("MULTILEADER", "1", *((code, "2F" if code == 341 else value) for code, value in LEADER))}, id="MULTILEADER-341"),
    *_entity("VIEWPORT", [], (331, "10"), (341, "10"))]
PLACED = dxf.insert("1", "BOLT", attributes=[("T", "a")])
DEFINED = dxf.entity("ATTDEF", "81", *dxf.at(0, 0), (1, "a"), (2, "T"))
OTHERS = [
    pytest.param({"entity": PLACED}, {"entity": dxf.insert("1", "BOLT", attributes=[("T", "b")])}, id="ATTRIB-1"),
    pytest.param({"entity": PLACED}, {"entity": dxf.insert("1", "BOLT", attributes=[("S", "a")])}, id="ATTRIB-2"),
    pytest.param({"entity": PLACED}, {"entity": dxf.insert("1", "BOLT", attributes=[("T", "a")], flags=1)}, id="ATTRIB-70=1"),
    pytest.param({"entity": PLACED}, {"entity": [*PLACED[:-1], (60, 1), PLACED[-1]]}, id="ATTRIB-60"),
    pytest.param({"entity": PLACED}, {"entity": [*PLACED[:-1], (101, "Embedded Object"), (1, "a\\Pb"), PLACED[-1]]}, id="ATTRIB-101"),
    *(pytest.param({"entity": dxf.insert("1", "P"), "block": dxf.block("P", DEFINED)}, {"entity": dxf.insert("1", "P"), "block": dxf.block("P", [*DEFINED, *more])}, id=name)
      for name, more in {"ATTDEF-70=1": [(70, 1)], "ATTDEF-70=2": [(70, 2)], "ATTDEF-101": [(101, "Embedded Object"), (3, "x"), (1, "y")]}.items()),
    pytest.param({"entity": dxf.insert("1", "P"), "block": dxf.block("P")}, {"entity": dxf.insert("1", "P"), "block": dxf.block("P", flags=4)}, id="BLOCK-70=4"),
    pytest.param({"entity": dxf.insert("1", "P"), "block": dxf.block("P")}, {"entity": dxf.insert("1", "P"), "block": dxf.block("P", path="x.dwg")}, id="BLOCK-1"),
    *(pytest.param({}, {"head": {name: [(70, value)]}}, id=f"HEADER-{name}={value}") for name, value in (("INSUNITS", 4), ("MEASUREMENT", 1), ("ATTMODE", 0), ("ATTMODE", 2))),
    pytest.param({}, {"objects": [(0, "SPATIAL_FILTER"), (5, "9")]}, id="SPATIAL_FILTER"),
    pytest.param({}, {"objects": [(0, "ACAD_PROXY_OBJECT"), (5, "9")]}, id="ACAD_PROXY_OBJECT")]


@pytest.mark.parametrize(("without", "with_code"), [*VISIBLE, *LAYER, *NUMBERS, *_styles(), *OTHERS])
def test_a_code_that_matters_changes_the_report(without: dict[str, Any], with_code: dict[str, Any]) -> None:
    assert _said(_report(_drawing(**without), "en")) != _said(_report(_drawing(**with_code), "en"))


# What the report does not evaluate, with the words that say so in every report. The numbers are the group codes.
NOT_EVALUATED = {
    "layers that are frozen in one viewport": "VIEWPORT 331, 341; also counted in a notice", "clipped blocks": "SPATIAL_FILTER; also counted in a notice", "masks": "WIPEOUT; MTEXT 90",
    "annotation scales": "ACDB_*OBJECTCONTEXTDATA", "transparency": "440", "hidden edges of 3D faces": "3DFACE 70", "the scale of an inserted block": "INSERT 41, 42, 43"}


def test_every_report_names_the_settings_that_are_not_evaluated() -> None:
    for language in ("zh", "en"):
        assert WORDS[language]["not_evaluated"] in _report(_drawing(), language).files["report.md"].decode()
    assert all(words in WORDS["en"]["not_evaluated"] for words in NOT_EVALUATED)
    # Of the numbers of a dimension: 78, 271, 272, 276, 277, 278 and 179 of its style.
    assert "Settings for decimals, zeros and the format of units are not applied" in WORDS["en"]["dimension_note"]
