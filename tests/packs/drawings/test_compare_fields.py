# SPDX-License-Identifier: AGPL-3.0-only
"""The comparison says "no difference" only about what it compared. Every value of the record of a drawing is changed alone,
and either the comparison shows it or its own list of what is not compared names it."""
from __future__ import annotations

import copy
import csv
import io
import json
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest

from pados.packs.drawings.compare import difference
from pados.packs.drawings.compare_words import TEXT
from pados.packs.drawings.facts import read_drawing
from pados.work_kinds.contract import Document, ToolInput, ToolResult
from tests.packs.drawings import drawing_files as dxf
from tests.packs.drawings.test_drawing_kinds import _compare, _document
from tests.work_kinds.test_work_kinds import kind

Path = tuple[Any, ...]
OWN = [(1001, "ACAD"), (1000, "DSTYLE"), (1002, "{"), (1070, 71), (1070, 1), (1070, 47), (1040, 0.1), (1070, 48), (1040, 0.2), (1070, 144), (1040, 25.4), (1002, "}")]
# What a report shows and the comparison leaves out, with the sentence that says so. Everything else has to show.
EXEMPT = {("preview",): "PREVIEW", ("preview_reason",): "PREVIEW", ("parts", "handles"): "HANDLES", ("hidden", "handles"): "HANDLES", ("texts", 0): "HANDLES",
          ("dimensions", 0): "HANDLES", ("notices", "COORDINATES_NOT_USABLE_AT"): "HANDLES"}
OTHER = {"MODEL": "PAPER", "PAPER": "MODEL", "STORED": "CALCULATED", "CALCULATED": "STORED", "LINEAR": "ALIGNED", "ALIGNED": "LINEAR", "DIAMETER": "RADIUS", "SOLID": "FILL",
         "FILL": "OTHER", "OTHER": "FILL", "VIEW": "FILL", "TOLERANCE": "LIMITS", "HIDDEN": "", "TOO_MUCH": "NOTHING_TO_DRAW"}


def rich() -> dict[str, Any]:
    """A drawing with something in every field of the record."""
    plate = dxf.plate()
    table = [*dxf.tables(dxf.layer("OLD", (290, 0)), [*dxf.layer("COLD")[:3], (70, 7)], [*dxf.layer("OFF")[:3], (62, -3)], dxf.dimension_style("ISO"))]
    more = [dxf.dimension("90", 32, (42, 10), (1, "<> \\S1/2;"), (2, "*D9"), *OWN), dxf.insert("91", "KIT", on="COLD"), dxf.insert("92", "KIT", on="OFF"),
            dxf.insert("93", "GONE", (60, 1)), dxf.words("94", "x", "OFF"), dxf.insert("95", "KIT", (67, 1), attributes=[("NO", "1")], flags=1),
            dxf.line("96", "nan", 0, 1, 1), dxf.insert("97", "LOOP"), dxf.words("98", "a\u202eb"), dxf.insert("9C", "NOWHERE"), dxf.entity("DIMENSION", "99", (3, "LOST"), (70, 33), *dxf.at(0, 0, 13), *dxf.at(3, 4, 14)),
            dxf.entity("VIEWPORT", "9A", (331, "10")), dxf.entity("THING", "9B")]
    entities = [tag for item in more for tag in item]
    blocks = [tag for item in (dxf.block("KIT", dxf.insert("80", "BOLT")), dxf.block("LOOP", dxf.insert("81", "LOOP")), dxf.block("*D9", dxf.words("82", "254"))) for tag in item]
    start = next(at for at, tag in enumerate(plate) if tag == (2, "BLOCKS")) + 1
    end = next(at for at, tag in enumerate(plate) if tag == (2, "ENTITIES")) + 1
    head = plate[:next(at for at, tag in enumerate(plate) if tag == (2, "TABLES")) - 1]
    old_table = plate[len(head):start - 2]
    tail = [(0, "SECTION"), (2, "OBJECTS"), (0, "SPATIAL_FILTER"), (0, "ENDSEC"), (0, "SECTION"), (2, "MORE"), (0, "ENDSEC"), (0, "EOF")]
    head[-1:-1] = [(9, "$ATTMODE"), (70, 2), (9, "$DWGCODEPAGE"), (3, "ANSI_1252")]
    return read_drawing(dxf.text([*head, *old_table, *table, *plate[start - 2:start], *blocks, *plate[start:end], *entities, *plate[end:-1], *tail]))


def _made(kind_name: str, documents: dict[str, tuple[Document, ...]]) -> ToolResult:
    tool = kind(kind_name).tool
    assert tool is not None
    return tool(ToolInput("t", "", {"language": "en"}, documents))


BASE = _document(dxf.drawing([dxf.words("1", "x")]))


def _with(record: dict[str, Any], version: int = 1) -> Document:
    facts = {key: value for key, value in record.items() if key != "texts"}
    return replace(BASE, version=version, passages=(replace(BASE.passages[0], source={"drawing": facts, "texts": record["texts"]}),))


def _walk(value: Any, path: Path = ()) -> Iterator[tuple[Path, Any]]:
    """Every value of the record, and every entry of a list or name as a whole."""
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, item in items:
        yield (*path, key), item
        if path or key not in {"schema", "preview"}:
            yield from _walk(item, (*path, key))


def _changed(record: dict[str, Any], path: Path, value: Any) -> dict[str, Any]:
    found = copy.deepcopy(record)
    parent = found
    for key in path[:-1]:
        parent = parent[key]
    if isinstance(value, dict | list):
        if isinstance(parent, list) and not (path[0] in {"dimensions", "texts"} and len(path) == 3) and not (len(path) > 2 and path[-2] == "layers" and path[0] in {"parts", "hidden"}):
            del parent[path[-1]]
        return found
    if path[0] == "notices" and value is True:
        del parent[path[-1]]  # a notice is there or it is not
    elif isinstance(value, bool):
        parent[path[-1]] = not value
        if path[-1] == "external" and value:
            parent["path"] = ""  # a block with a path is always external
    elif isinstance(value, int | float):
        parent[path[-1]] = value + 1
    elif value is None:
        parent[path[-1]] = 7
    else:
        known = path[0] in {"parts", "hidden", "dimensions", "not_read", "texts", "extents", "preview_reason"}
        parent[path[-1]] = OTHER[value] if known and value in OTHER else "HIDDEN" if path[0] == "texts" and path[-1] == 6 else f"{value}X"
    return found


def _exempt(path: Path) -> str | None:
    names = tuple(key for at, key in enumerate(path) if not (at == 1 and isinstance(key, int)))
    return next((code for start, code in EXEMPT.items() if names[:len(start)] == start), None)


def _columns(made: ToolResult) -> set[str]:
    """``file:column`` with its values: which columns a change reaches."""
    found = set()
    for name in ("parts.csv", "texts.csv", "dimensions.csv"):
        rows = list(csv.reader(io.StringIO(made.files[name].decode("utf-8-sig"), newline="")))
        found |= {f"{name}:{column[0]}={sorted(column[1:])}" for column in zip(*rows, strict=True)}
    return found


def test_the_drawing_of_this_test_has_every_field_and_notice() -> None:
    from pados.packs.drawings.words import WORDS

    record = rich()
    given = {*WORDS["en"]["notice"], "SECTIONS_NOT_READ"} - set(record["notices"])
    # These need a damaged file or another setting; each is a sentence with a number or a name like the others.
    assert given == {"END_MISSING", "TEXT_DAMAGED", "TEXT_BY_CODE_PAGE", "TEXT_CUT", "CODE_PAGE_UNKNOWN", "CODE_PAGE_DOUBTFUL", "ATTRIBUTES_NOT_SHOWN", "LEADERS_NOT_READ"}
    assert [name for name, value in record.items() if not value] == ["preview_reason"]


def test_every_value_that_a_report_shows_is_compared_or_named_as_not_compared() -> None:
    record = rich()
    plain, silent, reached = _made("DRAWING_REPORT", {"drawing": (_with(record),)}), [], set[str]()
    hidden_by_another: list[Path] = []
    before = _columns(plain)
    for path, value in _walk(record):
        other = _changed(record, path, value)
        if other == record or path == ("schema",):
            continue
        if path == ("extents", "reason"):
            other["extents"]["calculated"] = None
        made = _made("DRAWING_COMPARE", {"before": (_with(record),), "after": (_with(other, 2),)})
        result, code = json.loads(made.files["result.json"]), _exempt(path)
        report = _made("DRAWING_REPORT", {"drawing": (_with(other),)})
        if any(result["changes"].values()):
            found = {item.partition("=")[0] for item in _columns(report) - before}
            reached |= {name for name in found if f"{name.partition(':')[0]}:file_sha256" not in found}  # not by one row more or less
        elif {name: data for name, data in report.files.items() if name != "result.json"} == {name: data for name, data in plain.files.items() if name != "result.json"}:
            hidden_by_another.append(path)
        elif code is None or code not in result["not_compared"] or TEXT["en"]["not_compared"][code] not in made.files["comparison.md"].decode():
            silent.append(path)
    assert [(path, record[path[0]][path[1]]) for path in silent] == []
    # A part of LOOP, which contains itself, has no number whatever its other parts say.
    assert {(record[path[0]][path[1]]["block"], path[2]) for path in hidden_by_another if path[0] == "parts"} == {
        ("LOOP", name) for name in ("model", "paper", "model_hidden", "paper_hidden")}
    assert all(path[0] == "parts" or _exempt(path) for path in hidden_by_another)
    # The walk is only worth something when it reaches every column of every CSV file. The handles of a part also say how many more there are.
    left = {item.partition("=")[0] for item in before} - reached
    assert left == {"parts.csv:file_sha256", "texts.csv:file_sha256", "dimensions.csv:file_sha256", "texts.csv:handle", "dimensions.csv:handle"}


def test_every_new_notice_is_compared() -> None:
    record = rich()
    from pados.packs.drawings.words import WORDS

    for key in {*WORDS["en"]["notice"], "SECTIONS_NOT_READ"} - {"COORDINATES_NOT_USABLE_AT"}:
        other = copy.deepcopy(record)
        other["notices"] = {name: value for name, value in record["notices"].items() if name != key} if key in record["notices"] else {**record["notices"], key: 3}
        made = _made("DRAWING_COMPARE", {"before": (_with(record),), "after": (_with(other),)})
        assert [change[1] for change in json.loads(made.files["result.json"])["changes"]["notices"]] == [key]


def test_each_section_names_its_fields_and_only_speaks_about_those() -> None:
    made = _made("DRAWING_COMPARE", {"before": (_with(rich()),), "after": (_with(rich()),)})
    text = made.files["comparison.md"].decode()
    for language in TEXT.values():
        assert set(language["fields"]) == set(language["parts"]) == set(json.loads(made.files["result.json"])["changes"])
    assert all(f"Compared: {fields}." in text for fields in TEXT["en"]["fields"].values())
    assert text.count("No difference in these fields.") == 10 and "No difference." not in text and "## What was not compared" in text
    assert not any(change for changes in json.loads(made.files["result.json"])["changes"].values() for change in changes)


# --- the findings of the review, through real files -------------------------------------------------------------------
def _pair(first: str, second: str) -> Any:
    return dxf.drawing([dxf.insert("1", "BOLT", attributes=[("QTY", first)]), dxf.insert("2", "NUT", attributes=[("QTY", second)])], [dxf.block("BOLT"), dxf.block("NUT")])


def test_values_that_two_blocks_exchanged_are_a_difference() -> None:
    made, changes = _compare(_pair("4", "8"), _pair("8", "4"))
    assert {(change[0], change[1]) for change in changes["parts"]} == {("REMOVED", "BOLT: QTY = 4"), ("ADDED", "BOLT: QTY = 8"), ("REMOVED", "NUT: QTY = 8"), ("ADDED", "NUT: QTY = 4")}
    assert "2 items say the same but have another handle" in made.files["comparison.md"].decode()


def test_values_that_two_copies_of_one_block_exchanged_are_seen_by_their_handles() -> None:
    def drawing(first: str, second: str) -> Any:
        return dxf.drawing([dxf.words("A", "a"), dxf.words("B", "b"), dxf.insert("1", "BOLT", attributes=[("NO", first)]), dxf.insert("2", "BOLT", attributes=[("NO", second)])],
                           [dxf.block("BOLT")])

    _, changes = _compare(drawing("1", "2"), drawing("2", "1"))
    assert changes["texts"] == [["CHANGED", "ATTRIB NO", "model space, 0, 10", "1", "2"], ["CHANGED", "ATTRIB NO", "model space, 0, 20", "2", "1"]]


def test_a_factor_or_a_style_that_changes_the_number_is_a_difference() -> None:
    def drawing(style: str = "S1", **codes: object) -> Any:
        table = dxf.tables(dxf.dimension_style("S1", *((int(code[1:]), value) for code, value in codes.items())), dxf.dimension_style("S2"))
        return dxf.drawing([dxf.entity("DIMENSION", "A", (3, style), (70, 32), (42, 10))], table=table)

    for other in (drawing(c144=25.4), drawing(style="S2"), drawing(c71=1, c47=0.1), drawing(c72=1, c48=0.3), drawing(c45=0.5), drawing(c3="<> mm"), drawing(c170=1, c143=25.4)):
        assert [change[:2] for change in _compare(drawing(), other)[1]["dimensions"]] == [["CHANGED", "linear"]]


def test_the_path_of_an_external_reference_and_the_layer_of_a_part_are_compared() -> None:
    def reference(path: str) -> Any:
        return dxf.drawing([dxf.insert("1", "REF")], [dxf.block("REF", flags=4, path=path)])

    def parts(first: str, second: str) -> Any:
        return dxf.drawing([dxf.insert("1", "BOLT", on=first), dxf.insert("2", "NUT", on=second)], [dxf.block("BOLT"), dxf.block("NUT")])

    assert "rev_B.dwg" in _compare(reference("rev_A.dwg"), reference("rev_B.dwg"))[1]["blocks"][0][4]
    assert [change[:2] for change in _compare(parts("INSTALL", "OMIT"), parts("OMIT", "INSTALL"))[1]["parts"]] == [["CHANGED", "BOLT"], ["CHANGED", "NUT"]]


@pytest.mark.parametrize(("old", "new", "shown"), [
    ("x" * 400 + "A", "x" * 400 + "B", ("A", "B")), ("A" + "x" * 400, "B" + "x" * 400, ("A" + "x" * 239 + "…", "B" + "x" * 239 + "…")),
    ("a  b", "a b", ("a␣␣b", "a␣b")), ("a\nb", "a b", ("a⏎b", "a␣b")), ("x" * 400, "x" * 401, ("x", "xx"))])
def test_the_place_that_changed_in_a_long_text_is_visible(old: str, new: str, shown: tuple[str, str]) -> None:
    made, _ = _compare(dxf.drawing([dxf.entity("MTEXT", "1", *dxf.at(0, 0), (40, 2), (1, old.replace("\n", "\\P")))]),
                       dxf.drawing([dxf.entity("MTEXT", "1", *dxf.at(0, 0), (40, 2), (1, new.replace("\n", "\\P")))]))
    cells = next(line for line in made.files["comparison.md"].decode().splitlines() if line.startswith("| changed | MTEXT")).split(" | ")
    assert cells[3] != cells[4].removesuffix(" |") and cells[3].endswith(shown[0]) and cells[4].removesuffix(" |").endswith(shown[1])


def test_long_texts_without_a_pair_do_not_look_the_same() -> None:
    old, new = difference("x" * 400 + "A", "")[0], difference("", "x" * 400 + "B")[1]
    assert old != new and len(old) == len(new) == 240


def test_texts_that_differ_after_the_limit_are_different() -> None:
    from pados.packs.drawings.texts import MAX_TEXT

    assert len(_compare(*(dxf.drawing([dxf.words("1", "x" * MAX_TEXT + end)]) for end in "AB"))[1]["texts"]) == 1
