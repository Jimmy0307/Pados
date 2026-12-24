# SPDX-License-Identifier: AGPL-3.0-only
"""Quantities and numbers are those that the drawing shows: stacked fractions, hidden objects, constant and long attributes,
balloons, layers that are off, and signs that nobody sees."""
from __future__ import annotations

from typing import Any

import pytest

from pados.packs.drawings import texts
from pados.packs.drawings.facts import read_drawing
from pados.packs.drawings.passages import read_document
from pados.packs.drawings.picture import svg
from pados.work_kinds.contract import ToolRefused, ToolResult
from tests.packs.drawings import drawing_files as dxf
from tests.packs.drawings.test_drawing_kinds import _report, _rows

HIDE = (60, 1)


def _parts(made: ToolResult) -> dict[str, dict[str, str]]:
    return {row["block"]: row for row in _rows(made.files["parts.csv"])}


def _all(made: ToolResult) -> str:
    return "\n".join(data.decode("utf-8-sig") for data in made.files.values())


# --- stacks -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("raw", "plain"), [
    ('3\\S1/2;"', '3 1/2"'), ("12\\S3#4;", "12 3/4"), ("\\A1;1\\H0.7x;\\S1/2;", "1 1/2"), ("{\\fArial;7}{\\H0.5x;\\S1/8;}", "7 1/8"),
    ("10\\S2^ ;", "10^2"), ("m\\S2^ ;", "m^2"), ("10\\S^ 2;", "10_2"), ("10\\S+0.1^ ;", "10 +0.1"), ("10\\S^-0.1;", "10 -0.1"), ("10\\S^;", "10"),
    ("%%c10\\S+0.1^-0.2;", "Ø10 +0.1/-0.2"), ("<>\\S+0.1^ -0.2;", "<> +0.1/-0.2"), ("\\S1/2;3", "1/2 3"), ("\\S1/2; 3", "1/2 3"),
    ("\\S+1/2^-1/4;", "+1/2 / -1/4"), ("3\\S1/2", "3 1/2"), ("3\\S1\\/2;", "3 1/2")])
def test_a_stack_never_joins_the_number_beside_it(raw: str, plain: str) -> None:
    assert texts.paragraph(raw) == plain
    made = _report(dxf.drawing([dxf.dimension("1", 32, (42, 88.9), (1, raw)), dxf.entity("MTEXT", "2", *dxf.at(0, 0), (40, 2), (1, raw))]))
    assert _rows(made.files["dimensions.csv"])[0]["overridden_text"].lstrip("'") == plain
    assert _rows(made.files["texts.csv"])[0]["text"].lstrip("'") == plain
    passages = read_document(dxf.text(dxf.drawing([dxf.entity("MTEXT", "2", *dxf.at(0, 0), (40, 2), (1, raw))])))["passages"]
    assert plain in [passage["text"] for passage in passages]


@pytest.mark.parametrize(("raw", "plain"), [("%%129 10 %%127 %%128 0.1", "Ø 10 ° ± 0.1"), ("%%177", "±"), ("%%150 %%300 %%x", "%%150 %%300 %%x"), ("%%oA%%O", "A")])
def test_numbered_signs_are_the_ones_of_the_font_and_an_unknown_one_stays(raw: str, plain: str) -> None:
    assert texts.line(raw) == plain


# --- objects that are switched off ------------------------------------------------------------------------------------
def _states() -> Any:
    """A dynamic block with three states, of which one is shown, placed twice."""
    sizes = [dxf.block(name, dxf.line("9", 0, 0, 5, 0)) for name in ("M6", "M8", "M10")]
    chosen = dxf.block("SET", dxf.insert("11", "M6"), dxf.insert("12", "M8", HIDE), dxf.insert("13", "M10", HIDE, x=900))
    return dxf.drawing([dxf.insert("20", "SET"), dxf.insert("21", "SET", x=10)], [*sizes, chosen])


def test_hidden_states_of_a_block_are_no_quantity_and_are_listed() -> None:
    made = _report(_states(), "en")
    assert {name: row["quantity_model_space"] for name, row in _parts(made).items()} == {"M6": "2", "SET": "2"}
    report = made.files["report.md"].decode()
    assert "## Objects that are switched off" in report and "| INSERT | M8 | 1 | 0 | block SET | 12 |" in report
    record = read_drawing(dxf.text(_states()))
    assert record["extents"]["calculated"] == [0, 0, 15, 0] and record["notices"] == {"HIDDEN_OBJECTS": 2}
    assert "DRAWING_HIDDEN_OBJECTS:2" in read_document(dxf.text(_states()))["warnings"]


def test_no_kind_of_hidden_object_reaches_a_number_a_text_or_the_preview() -> None:
    objects = [dxf.words("2", "UNSEEN", x=500), dxf.entity("MTEXT", "3", *dxf.at(500, 0), (40, 2), (1, "UNSEEN")), dxf.dimension("4", 32, (42, 77), (1, "UNSEEN")),
               dxf.line("5", 0, 0, 500, 500), dxf.insert("6", "BOLT", x=500, attributes=[("NO", "UNSEEN")]), dxf.entity("HATCH", "7"),
               dxf.entity("POLYLINE", "8", (70, 0)) + dxf.entity("VERTEX", "9", *dxf.at(500, 0)) + [(0, "SEQEND")]]
    hidden = [[*item[:3], HIDE, *item[3:]] for item in objects]
    made = _report(dxf.drawing([dxf.line("1", 0, 0, 10, 10), *hidden], [dxf.block("BOLT", dxf.line("A", 0, 0, 1, 1))]), "en")
    assert "UNSEEN" not in _all(made) and "| Dimensions |" not in _all(made)
    record = read_drawing(dxf.text(dxf.drawing([dxf.line("1", 0, 0, 10, 10), *hidden], [dxf.block("BOLT")])))
    assert record["extents"]["calculated"] == [0, 0, 10, 10] and record["not_read"] == [] and record["parts"] == []
    assert record["entities"] == [{"type": "LINE", "model": 1, "paper": 0, "blocks": 0}]
    assert {(item["type"], item["count"]) for item in record["hidden"]} == {(kind, 1) for kind in (
        "TEXT", "MTEXT", "DIMENSION", "LINE", "INSERT", "ATTRIB", "HATCH", "POLYLINE")}


def test_a_hidden_attribute_is_kept_and_marked() -> None:
    drawing = dxf.drawing([dxf.insert("1", "BOLT", attributes=[("WEIGHT", "12 kg")], flags=1)], [dxf.block("BOLT")])
    made = _report(drawing, "en")
    assert _parts(made)["BOLT"] | {"attribute WEIGHT": "12 kg", "hidden_attributes": "WEIGHT"} == _parts(made)["BOLT"]
    assert _rows(made.files["texts.csv"])[0]["attribute_state"] == "hidden"
    assert "1 attributes are set not to be shown" in made.files["report.md"].decode()


# --- attributes -------------------------------------------------------------------------------------------------------
def _definition(handle: str, tag: str, value: str, flags: int, *more: tuple[int, object]) -> Any:
    return dxf.entity("ATTDEF", handle, *dxf.at(0, 0), (40, 2), (1, value), (3, "?"), (2, tag), (70, flags), *more)


def test_a_constant_attribute_is_a_fact_of_every_part() -> None:
    part = dxf.block("PART", _definition("30", "MATERIAL", "SUS304", 2), _definition("31", "NO", "default", 0), _definition("32", "GRADE", "A2", 3))
    made = _report(dxf.drawing([dxf.insert("1", "PART", attributes=[("NO", "7")]), dxf.insert("2", "PART", attributes=[("NO", "7"), ("MATERIAL", "SUS304")])], [part]))
    rows = [row for row in _rows(made.files["parts.csv"]) if row["block"] == "PART"]
    assert {(row["attribute NO"], row["attribute MATERIAL"], row["attribute GRADE"], row["hidden_attributes"]) for row in rows} == {("7", "SUS304", "A2", "GRADE")}
    assert "SUS304" in made.files["preview.svg"].decode() and "A2" not in made.files["preview.svg"].decode()


def test_a_constant_and_an_own_value_of_the_same_tag_say_which_is_which() -> None:
    part = dxf.block("PART", _definition("30", "MAT", "AL6061", 2), _definition("31", "NO", "", 0))
    made = _report(dxf.drawing([dxf.insert("1", "PART", attributes=[("MAT", "SUS304"), ("NO", "7")])], [part]), "en")
    row = _parts(made)["PART"]
    assert (row["attribute MAT"], row["attribute NO"]) == ("SUS304 (of this insertion) / AL6061 (constant of the block)", "7")
    assert "MAT = SUS304 (value of this insertion); NO = 7; MAT = AL6061 (constant in the definition of the block)" in made.files["report.md"].decode()


def test_an_attribute_of_several_lines_keeps_all_of_them() -> None:
    long = [(101, "Embedded Object"), (70, 1), *dxf.at(0, 0), (3, "first line\\Pdo NOT order, "), (1, "superseded"), (1001, "ACAD"), (1000, "x")]
    attribute = dxf.entity("ATTRIB", "2", *dxf.at(0, 0), (40, 2), (1, "first line"), (2, "NOTE"), (70, 0), *long)
    made = _report(dxf.drawing([[*dxf.entity("INSERT", "1", (66, 1), (2, "P"), *dxf.at(0, 0)), *attribute, (0, "SEQEND")]], [dxf.block("P")]))
    assert _rows(made.files["texts.csv"])[0]["text"] == _parts(made)["P"]["attribute NOTE"] == "first line\ndo NOT order, superseded"


# --- balloons ---------------------------------------------------------------------------------------------------------
def _balloon(*attributes: tuple[str, str], block: str = "1F", context: str = "1F", kind: int = 1) -> Any:
    lines = [(302, "LEADER{"), (304, "LEADER_LINE{"), (341, "99"), (305, "}"), (303, "}")]
    return dxf.entity("MULTILEADER", "C", (330, "2"), (300, "CONTEXT_DATA{"), (290, 0), (296, 1), (341, context), *lines, (301, "}"), (172, kind), (344, block),
                      *(tag for definition, text in attributes for tag in ((330, definition), (177, 0), (44, 0), (302, text))))


def _with_records(entities: Any) -> Any:
    records = dxf.section("TABLES", [(0, "TABLE"), (2, "BLOCK_RECORD"), (0, "BLOCK_RECORD"), (5, "1F"), (2, "BALLOON"), (0, "ENDTAB")])
    return dxf.drawing(entities, [dxf.block("BALLOON", _definition("30", "ITEM", "?", 0))], table=records)


def test_the_number_in_a_balloon_is_read_with_its_block() -> None:
    made = _report(_with_records([_balloon(("30", "ITEM-7")), dxf.insert("D", "BALLOON", attributes=[("ITEM", "ITEM-7")])]), "en")
    row, report = _parts(made)["BALLOON"], made.files["report.md"].decode()
    assert (row["attribute ITEM"], row["quantity_model_space"], row["references"], row["handles"]) == ("ITEM-7", "1", "1", "D")
    assert "| BALLOON | 1 | 1 | 0 | 1 |  |" in report  # references, model space, paper space, leaders
    assert "## Blocks shown by leaders" in report and "| BALLOON | 1 | 0 | model space | 0 | C | ITEM = ITEM-7 |" in report
    assert {(row["type"], row["tag"], row["text"]) for row in _rows(made.files["texts.csv"])} >= {("MULTILEADER", "ITEM", "ITEM-7")}
    assert "could not be read" not in made.files["report.md"].decode()


def test_a_block_that_a_leader_shows_is_in_no_quantity() -> None:
    """Two bolts, a leader that shows the bolt, one inside a kit that stands twice, and one on a layer that is off."""
    records = dxf.section("TABLES", [(0, "TABLE"), (2, "BLOCK_RECORD"), (0, "BLOCK_RECORD"), (5, "1F"), (2, "BOLT"), (0, "ENDTAB")])
    off = dxf.tables([*dxf.layer("OFF")[:3], (62, -3)])
    kit, bolt = dxf.block("KIT", _balloon()), dxf.block("BOLT", dxf.insert("31", "NUT"))
    entities = [dxf.insert("1", "BOLT"), dxf.insert("2", "BOLT"), _balloon(), [(0, "MULTILEADER"), (5, "D"), (8, "OFF"), *_balloon()[3:]], dxf.insert("3", "KIT"), dxf.insert("4", "KIT")]
    tags = dxf.drawing(entities, [bolt, kit, dxf.block("NUT")], table=[*records, *off])
    made, record = _report(tags, "en"), read_drawing(dxf.text(tags))
    assert {name: (row["quantity_model_space"], row["references"]) for name, row in _parts(made).items()} == {"BOLT": ("2", "2"), "KIT": ("2", "2"), "NUT": ("2", "1")}
    assert {block["name"]: (block["placed"], block["model"], block["leaders"]) for block in record["blocks"]} == {"BOLT": (2, 2, 3), "KIT": (2, 2, 0), "NUT": (1, 2, 0)}
    assert [(item["place"], item["model"], item["model_hidden"]) for item in record["leader_blocks"]] == [("BLOCK KIT", 2, 0), ("MODEL", 2, 1)]
    assert "a column of its own" in made.files["report.md"].decode() and "(a balloon) is counted" not in made.files["report.md"].decode()


def test_the_block_that_a_leader_shows_is_compared() -> None:
    from tests.packs.drawings.test_drawing_kinds import _compare

    _, changes = _compare(_with_records([_balloon(("30", "7"))]), _with_records([_balloon(("30", "8"))]))
    assert [change[:2] for change in changes["leaders"]] == [["REMOVED", "BALLOON: ITEM = 7"], ["ADDED", "BALLOON: ITEM = 8"]] and changes["parts"] == []


@pytest.mark.parametrize("leader", [_balloon(("30", "ITEM-7"), block="0", context="0"), _balloon(("30", "ITEM-7"), block="77", context="77"), _balloon(kind=3)],
                         ids=["no-block", "unknown-block", "tolerance"])
def test_a_leader_whose_content_is_not_known_says_so(leader: Any) -> None:
    made = _report(_with_records([leader]), "en")
    assert "The content of 1 leaders (a block or a tolerance) could not be read." in made.files["report.md"].decode()


def test_the_text_of_a_leader_is_not_taken_from_its_lines() -> None:
    text = [(300, "CONTEXT_DATA{"), (290, 1), (304, "3\\S1/2; REF"), (172, 1), (302, "LEADER{"), (304, "LEADER_LINE{"), (305, "}"), (303, "}"), (301, "}"), (172, 2)]
    made = _report(dxf.drawing([dxf.entity("MULTILEADER", "C", *text)]))
    assert [row["text"] for row in _rows(made.files["texts.csv"])] == ["3 1/2 REF"]
    assert made.evidence["notices"] == []  # 172 in the context data is the direction of the text, not the kind of content


# --- layers that are off or frozen ------------------------------------------------------------------------------------
def test_what_stands_on_a_layer_that_is_off_or_frozen_is_its_own_number() -> None:
    table = dxf.tables([*dxf.layer("OLD"), (62, -7)][:4] + [(62, -7)], [*dxf.layer("COLD")[:3], (70, 1)])
    kit = dxf.block("KIT", dxf.insert("31", "BOLT"), dxf.insert("32", "NUT", on="PARTS"), dxf.insert("33", "BOLT", on="COLD"))
    entities = [dxf.insert("1", "BOLT"), dxf.insert("2", "BOLT", (70, 3), on="OLD"), dxf.insert("3", "KIT"), dxf.insert("4", "KIT", on="OLD"),
                dxf.insert("5", "KIT", on="COLD"), dxf.words("6", "old note", "OLD")]
    made = _report(dxf.drawing(entities, [dxf.block("BOLT"), dxf.block("NUT"), kit], table=table), "en")
    found = {name: (row["quantity_model_space"], row["of_model_space_on_layers_off_or_frozen"]) for name, row in _parts(made).items()}
    # BOLT: 1 + 3 off, and in each KIT one on layer 0, which takes the layer of the KIT, and one frozen. NUT: gone only in the frozen KIT.
    assert found == {"BOLT": ("10", "8"), "KIT": ("3", "2"), "NUT": ("3", "1")}
    report = made.files["report.md"].decode()
    assert "10 (8 of them on layers that are off or frozen)" in report and "| model space | OLD (off) | TEXT | 6 | old note |" in report
    assert _rows(made.files["texts.csv"])[0]["layer_state"] == "off"


# --- signs that nobody sees -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sign", ["\u202e", "\u202a", "\u2066", "\u2069", "\u200e", "\u200f", "\u061c", "\u200b", "\ufeff"])
def test_signs_that_change_the_order_are_visible_everywhere(sign: str) -> None:
    from dataclasses import replace

    from pados.work_kinds.contract import ToolInput
    from tests.packs.drawings.test_drawing_kinds import _document
    from tests.work_kinds.test_work_kinds import kind

    name = f"M{sign}8"
    tags = dxf.drawing([dxf.words("1", f"QTY {sign}0021", name), dxf.insert("2", name, attributes=[(f"T{sign}", f"v{sign}")]),
                        dxf.dimension("3", 32, (42, 5), (1, f"\\U+{ord(sign):04X}12"))], [dxf.block(name), dxf.block("X", flags=4, path=f"a{sign}b.dwg")])
    shown = replace(_document(tags), title=f"plan{sign}fxd", file_name=f"plan{sign}fxd.dxf")
    for name_of_kind, documents in (("DRAWING_REPORT", {"drawing": (shown,)}), ("DRAWING_COMPARE", {"before": (shown,), "after": (shown,)})):
        tool = kind(name_of_kind).tool
        assert tool is not None
        made = tool(ToolInput(f"job{sign}", "", {"language": "en"}, documents))
        assert sign not in _all(made).removeprefix("\ufeff") and f"U+{ord(sign):04X}" in _all(made)
        assert "signs that nobody sees" in _all(made)
    passages = read_document(dxf.text(tags))
    assert not any(sign in passage["text"] for passage in passages["passages"]) and "DRAWING_UNSEEN_SIGNS:6" in passages["warnings"]


# --- the picture ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("change", [{"lines": [['0"/><script>alert(1)</script>', 0]]}, {"size": ["x", 1]}, {"words": [[0, 0, None, 0, "start", "a"]]},
                                    {"lines": [[1]]}, {"size": [-400, 5]}, {"lines": [[]]}])
def test_a_stored_picture_that_is_no_picture_is_refused(change: dict[str, Any]) -> None:
    picture = {"size": [10, 10], "lines": [[0, 0, 5, 5]], "words": [[1, 1, 2, 0, "start", "a"]]}
    assert b"M0 0L5 5" in svg(picture, "t")
    with pytest.raises(ToolRefused, match="WORK_DOCUMENT_IMPORT_AGAIN"):
        svg({**picture, **change}, "t")


def test_long_names_and_texts_that_differ_late_stay_different() -> None:
    names = ["B" * 300 + end for end in "12"]
    record = read_drawing(dxf.text(dxf.drawing([dxf.insert("1", names[0]), dxf.insert("2", names[1])], [dxf.block(name) for name in names])))
    assert [block["model"] for block in record["blocks"]] == [1, 1]
