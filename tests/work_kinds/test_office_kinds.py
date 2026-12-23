# SPDX-License-Identifier: AGPL-3.0-only
"""Office files made by the kinds: structure, content read back by the reader of the pack, and what never gets in."""
from __future__ import annotations

import io
import posixpath
import re
import zipfile
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from pados.packs.files import excel, slides
from pados.packs.files.blocks import Code, Grid, parse
from pados.packs.files.errors import ReadError
from pados.packs.files.office import read_office
from pados.packs.files.package import Part, write
from pados.packs.files.work_kinds import original
from pados.project_knowledge.parsers import parse as import_file
from pados.work_kinds import inputs
from pados.work_kinds.cells import Cell
from pados.work_kinds.contract import Document, Outcome, ToolRefused, ToolResult
from pados.work_kinds.inputs import InputRefused
from tests.work_kinds.test_work_kinds import document, given, kind

OFFICE = "application/vnd.openxmlformats-officedocument"
TEXT = """Intro **bold** and [site](https://example.org/a?b=1&c=2).

# One & only

- first
  1. inner

  still first

| Name | Value |
| --- | --- |
| <a> | =1+1 |

After the table.

```
def f():
\treturn "<x>"
```

## Two

<script>alert(1)</script>
"""


def run(name: str, *documents: Document, **values: Any) -> ToolResult:
    found = kind(name)
    assert found.tool is not None
    return found.tool(given("document", *documents, **(values if documents else inputs.clean(found, values))))


def only(found: ToolResult) -> bytes:
    [data] = found.files.values()
    return data


def check_package(data: bytes) -> dict[str, ET.Element]:
    """Every part has a type, every relationship an existing internal target, and nothing can run or call out."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        parts = {name: ET.fromstring(archive.read(name)) for name in archive.namelist()}
        assert {item.compress_type for item in archive.infolist()} == {zipfile.ZIP_STORED}
        assert {item.date_time for item in archive.infolist()} == {(1980, 1, 1, 0, 0, 0)}
    typed = {str(item.get("PartName")).lstrip("/") for item in parts["[Content_Types].xml"] if item.get("PartName")}
    assert typed == {name for name in parts if not name.endswith(".rels") and name != "[Content_Types].xml"}
    for name, root in parts.items():
        if name.endswith(".rels"):
            folder = posixpath.dirname(posixpath.dirname(name))
            assert len({item.get("Id") for item in root}) == len(root)
            for item in root:
                assert item.get("TargetMode") is None
                assert posixpath.normpath(posixpath.join(folder, str(item.get("Target")))) in parts
    assert not re.search(rb"vbaProject|oleObject|<w:hyperlink|hlinkClick|<w:fldSimple|<w:instrText|<f>|attachedTemplate", data)
    return parts


def test_word_has_headings_lists_tables_and_plain_links() -> None:
    found = run("TEXT_TO_WORD", source=TEXT)
    data = only(found)
    parts = check_package(data)
    assert found.outcome is Outcome.COMPLETE
    blocks = read_office(data, OFFICE)["blocks"]
    texts = [(item.get("style"), item["text"]) for item in blocks if "text" in item]
    assert texts == [("Title", "Title"), ("", "Intro bold and site (https://example.org/a?b=1&c=2)."), ("Heading1", "One & only"),
                     ("ListParagraph", "first"), ("ListParagraph", "inner"), ("", "still first"), ("", "After the table."),
                     ("Code", 'def f():\n\treturn "<x>"'), ("Heading2", "Two"), ("", "<script>alert(1)</script>")]
    assert [item["rows"] for item in blocks if "rows" in item] == [[["Name", "Value"], ["<a>", "=1+1"]]]
    styles = {item.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}styleId") for item in parts["word/styles.xml"]}
    assert {style for style, _ in texts if style} <= styles


def test_a_second_numbered_list_starts_again_at_its_own_number() -> None:
    parts = check_package(only(run("TEXT_TO_WORD", source="1. a\n2. b\n\ntext\n\n5. c\n")))
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    assert [item.get(f"{w}val") for item in parts["word/numbering.xml"].iter(f"{w}startOverride")] == ["1", "5"]


def test_a_picture_is_left_out_and_the_result_is_partial() -> None:
    found = run("TEXT_TO_WORD", source="![the plan](https://example.org/x.png)")
    assert found.outcome is Outcome.PARTIAL and found.evidence["pictures_left_out"] == 1
    assert read_office(only(found), OFFICE)["blocks"][1]["text"] == "[the plan]"


def test_an_imported_text_keeps_its_paragraphs_and_tables() -> None:
    source = "First.\n\n\nSecond.\n\n# H\n\n" + "x" * 1600 + "\n\n| a |\n| - |\n| 1 |\n\nLast.\n"
    markdown = document("t.md", source)
    assert re.sub(r"\n{2,}", "\n\n", original(markdown)).strip() == re.sub(r"\n{2,}", "\n\n", source).strip()
    blocks = read_office(only(run("TEXT_TO_WORD", markdown)), OFFICE)["blocks"]
    assert [len(item.get("text", "")) for item in blocks] == [5, 6, 7, 1, 1600, 0, 5]
    plain = read_office(only(run("TEXT_TO_WORD", document("t.txt", "# not a heading\n*star*"))), OFFICE)["blocks"]
    assert [item["text"] for item in plain[1:]] == ["# not a heading", "*star*"]


def test_slides_follow_the_headings_and_drop_nothing() -> None:
    long = "這是很長的一段。" * 200
    data = only(run("TEXT_TO_SLIDES", source=f"{TEXT}\n{long}\n\n# Empty\n"))
    check_package(data)
    units = import_file("pptx", data).units
    assert [unit.section for unit in units][:3] == ["Title", "Title", "One & only"] and units[-1].text == "Empty"
    body = "".join(unit.text.removeprefix(f"{unit.section}\n").replace("\n", "") for unit in units if unit.section == "Two")
    assert body == f"<script>alert(1)</script>{long}"


def test_a_long_table_repeats_its_header_and_a_wide_one_is_refused() -> None:
    rows = "".join(f"| {number} | text |\n" for number in range(40))
    [grid] = parse(f"| n | t |\n| - | - |\n{rows}").blocks
    assert isinstance(grid, Grid)
    made = slides.slides_of("T", [grid])
    seen = [row for slide in made if slide.grid for row in slide.grid.rows[1:]]
    assert seen == list(grid.rows[1:]) and len(made) > 3
    with pytest.raises(ToolRefused, match="SLIDE_TABLE_TOO_WIDE"):
        run("TEXT_TO_SLIDES", source="|" + "a|" * 11 + "\n|" + "-|" * 11)


def cells_of(*rows: tuple[str, ...]) -> tuple[tuple[Cell, ...], ...]:
    return tuple(tuple(map(Cell, row)) for row in rows)


def test_excel_numbers_keep_their_digits_and_nothing_is_a_formula() -> None:
    table = 'code,amount,text\n007,"1,234.5",=1+1\n12345678901234567,-3,+886\n1000,0.1,@x\n_x0041_,,\'q\n'
    data = only(run("TABLE_TO_EXCEL", table=table))
    check_package(data)
    cells = {item["at"]: (item["type"], item["value"]) for item in read_office(data, OFFICE)["sheets"][0]["cells"]}
    assert {at for at, (sort, _) in cells.items() if sort == "number"} == {"B2", "B3", "A4", "B4"}
    assert cells["B2"][1] == "1234.5" and cells["A2"] == ("text", "007") and cells["C2"] == ("text", "=1+1")
    assert cells["A3"] == ("text", "12345678901234567") and cells["C3"] == ("text", "+886") and "B5" not in cells
    assert cells["A5"][1] == "_x005F_x0041_"  # Excel shows _x0041_


@pytest.mark.parametrize("cell", ["=1", "+1", "-A1", "@SUM", "'x", "007", "1" * 20, "1.10", "1E5", "1,234", "＝1+1"])
def test_text_that_excel_would_change_is_marked_as_text(cell: str) -> None:
    sheet = check_package(excel.xlsx("t", [excel.Sheet("s", cells_of(("h",), (cell,)))]))["xl/worksheets/sheet1.xml"]
    [second] = [item for item in sheet.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c") if item.get("r") == "A2"]
    assert second.get("s") == "2" and second.get("t") == "inlineStr"


def test_every_table_of_a_markdown_document_gets_a_sheet() -> None:
    markdown = document("t.md", "| a |\n| - |\n| 1 |\n\ntext\n\n| b |\n| - |\n| x \\| y |\n")
    sheets = read_office(only(run("TABLE_TO_EXCEL", markdown)), OFFICE)["sheets"]
    assert [(item["sheet"], [cell["value"] for cell in item["cells"]]) for item in sheets] == [
        ("Table 1", ["a", "1"]), ("Table 2", ["b", "x | y"])]
    with pytest.raises(ToolRefused, match="WORK_DOCUMENT_HAS_NO_TABLE"):
        run("TABLE_TO_EXCEL", document("t.md", "no table"))


def test_a_csv_file_with_two_readings_is_refused() -> None:
    with pytest.raises(ToolRefused, match="TABLE_SEPARATOR_NOT_CERTAIN"):
        run("TABLE_TO_EXCEL", document("t.csv", "a;b,c\n1;2,3\n"))
    assert run("TABLE_TO_EXCEL", document("t.csv", "a,b\n1,x | b: y\n")).outcome is Outcome.COMPLETE


def test_sheet_names_are_accepted_by_excel() -> None:
    names = excel.sheet_names(["a/b:c", "A b C", "x" * 40, "x" * 41, "'", "History", ""])
    assert len({name.lower() for name in names}) == 7 and all(0 < len(name) <= 31 for name in names)
    assert not any(set(name) & set("[]:*?/\\") or name.lower() == "history" for name in names)


def test_control_characters_do_not_break_the_file() -> None:
    assert check_package(excel.xlsx("a\x00b", [excel.Sheet("s", cells_of(("h\x0b",), ("\ud800",)))]))


def test_the_container_refuses_an_outside_target() -> None:
    with pytest.raises(ReadError):
        write("t", "a.xml", [Part("a.xml", "x", "<a/>")], {"a.xml": [("image", "https://example.org/x.png")]})


@pytest.mark.parametrize("name", ["TEXT_TO_WORD", "TEXT_TO_SLIDES", "TABLE_TO_EXCEL"])
def test_same_bytes_and_one_source(name: str) -> None:
    field = "table" if name == "TABLE_TO_EXCEL" else "source"
    assert run(name, **{field: "a,b\n1,2"}) == run(name, **{field: "a,b\n1,2"})
    with pytest.raises(InputRefused, match="SOURCE_MISSING"):
        run(name)
    with pytest.raises(ToolRefused, match="SOURCE_GIVEN_TWICE"):
        run(name, document("t.md", "x"), **{field: "x"})


@pytest.mark.parametrize("prefix", ["", "> ", "  "])
def test_a_table_row_with_more_cells_than_the_header_is_refused_with_its_line(prefix: str) -> None:
    text = "\n".join(f"{prefix}{line}" for line in ("| a | b |", "| - | - |", "| 1 | 2 | |", "| 1 | x \\| y | LOST |"))
    for name in ("TEXT_TO_WORD", "TEXT_TO_SLIDES"):
        with pytest.raises(InputRefused, match="MARKDOWN_ROW_TOO_LONG: 6"):
            run(name, source=f"Text.\n\n{text}")
    with pytest.raises(ToolRefused, match="MARKDOWN_ROW_TOO_LONG"):
        run("TABLE_TO_EXCEL", document("t.md", text))


def test_a_deep_list_is_whole_or_refused() -> None:
    deep = "\n".join(f"{'  ' * level}- level {level}" for level in range(30))
    text = "\n".join(block["text"] for block in read_office(only(run("TEXT_TO_WORD", source=deep)), OFFICE)["blocks"])
    assert all(f"level {level}" in text for level in range(30))
    for source in ("- " * 80 + "end", ">" * 120 + "end"):
        with pytest.raises(InputRefused, match="MARKDOWN_TOO_DEEP: 1"):
            run("TEXT_TO_WORD", source=source)


def test_unused_addresses_titles_and_a_very_high_number_stay_in_the_text() -> None:
    source = "[a](https://example.org/a \"Tip\") [b][used]\n\n[used]: https://example.org/u\n[spare]: https://example.org/s\n\n123456789. item"
    data = only(run("TEXT_TO_WORD", source=source))
    text = "\n".join(block["text"] for block in read_office(data, OFFICE)["blocks"])
    assert 'https://example.org/a, "Tip"' in text and "[spare]: https://example.org/s" in text and "[used]" not in text
    assert "123456789. item" in text
    starts = [int(found) for found in re.findall(rb'startAt="(\d+)"', only(run("TEXT_TO_SLIDES", source="40000. a\n\n7. b")))]
    assert all(number <= 32_767 for number in starts)


def test_indented_code_of_an_imported_document_keeps_its_indentation() -> None:
    source = "Intro\n\n" + "\n".join(f"    line {n}\n        deep  {n}" for n in range(200))
    [code] = [block for block in parse(original(document("t.md", source))).blocks if isinstance(block, Code)]
    assert code.text.split("\n")[1] == "    deep  0" and len(code.text.split("\n")) == 400


def test_a_very_tall_table_row_goes_on_over_several_slides() -> None:
    [grid] = parse(f"| n | t |\n| - | - |\n| 1 | {'word ' * 900}|\n| 2 | end |").blocks
    assert isinstance(grid, Grid)
    made = [slide.grid for slide in slides.slides_of("T", [grid]) if slide.grid]
    assert len(made) > 3 and "".join("".join(run.text for run in row[1]) for item in made for row in item.rows[1:]) == "word " * 899 + "wordend"
    assert all(slides._lines("".join(run.text for run in row[1]), slides._TABLE_CHARS // 2) <= slides._TABLE_LINES
               for item in made for row in item.rows)
