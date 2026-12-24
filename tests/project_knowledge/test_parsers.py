# SPDX-License-Identifier: AGPL-3.0-only
"""Each format gives units a person can find again; hostile and damaged files give one closed code."""
from __future__ import annotations

import json
from typing import Any

import pytest

from pados.project_knowledge import extraction
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.parsers import ParseRefused, parse
from pados.project_knowledge.units import UNIT_CHARS, anchor_label
from tests.project_knowledge.files import S, cell, docx, package, paragraph, pptx, shape, xlsx


def _labels(kind: str, data: bytes) -> list[tuple[str, str]]:
    return [(anchor_label(unit.anchor), unit.text) for unit in parse(kind, data).units]


def test_markdown_keeps_heading_path_and_lines_and_ignores_headings_inside_code() -> None:
    parsed = parse("markdown", b"# Title\nintro\n\n## Part\nbody\n```\n# not a heading\n```\n")
    assert parsed.title == "Title"
    assert [(unit.section, unit.anchor["line_start"]) for unit in parsed.units] == [("Title", 1), ("Title > Part", 4)]
    assert "# not a heading" in parsed.units[1].text


def test_text_units_cover_every_line_once() -> None:
    lines = [f"line {number} " + "x" * 90 for number in range(1, 101)]
    units = parse("text", "\r\n".join(lines).encode()).units
    assert [unit.anchor["line_start"] for unit in units[1:]] == [unit.anchor["line_end"] + 1 for unit in units[:-1]]
    assert "\n".join(unit.text for unit in units) == "\n".join(lines)
    assert all(len(unit.text) <= UNIT_CHARS + 100 for unit in units)


def test_html_drops_scripts_and_never_shows_an_address() -> None:
    page = (b"<html><head><title>My page</title><style>.a{}</style></head>\n<body>\n<h1>Top</h1>\n<p>Hello &amp; bye"
            b"<img src='http://evil.example/x.png'></p><script>steal()</script>\n<p>Second</p></body></html>")
    parsed = parse("html", page)
    text = "\n".join(unit.text for unit in parsed.units)
    assert parsed.title == "My page" and text == "Top\nHello & bye\nSecond"
    assert parsed.units[0].anchor == {"kind": "lines", "line_start": 3, "line_end": 5, "heading": "Top"}


def test_docx_blocks_headings_tables_and_unread_macros() -> None:
    table = "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>b</w:t></w:r></w:p>" \
            "</w:tc></w:tr></w:tbl>"
    data = docx(paragraph("Intro", "Heading1") + paragraph("Body") + table, word__vbaProject_dot_bin=b"macro")
    parsed = parse("docx", data)
    assert parsed.title == "Intro" and parsed.warnings == ["NOT_READ:macros"]
    assert [(anchor_label(unit.anchor), unit.text) for unit in parsed.units] == [("block 1-3", "Intro\nBody\na | b")]


def test_pptx_gives_the_slide_number_and_keeps_speaker_notes_apart() -> None:
    table = ("<p:graphicFrame><a:tbl><a:tr><a:tc><a:txBody><a:p><a:r><a:t>a</a:t></a:r></a:p></a:txBody></a:tc><a:tc><a:txBody>"
             "<a:p><a:r><a:t>b</a:t></a:r></a:p></a:txBody></a:tc></a:tr></a:tbl></p:graphicFrame>")
    data = pptx((shape("Plan", "title") + shape("Body") + table + shape("7", "sldNum"),
                 shape("Say this", "body") + shape("1", "sldNum") + shape("", "sldImg")), (" ", ""),
                (f"<p:grpSp>{shape('Inside a group')}</p:grpSp>", ""), hidden=3, ppt__media__image1_dot_png=b"x")
    parsed = parse("pptx", data)
    assert parsed.title == "Plan" and parsed.warnings == ["HIDDEN_SLIDE_INCLUDED", "NOT_READ:media"]
    assert [(anchor_label(unit.anchor), unit.text, unit.section) for unit in parsed.units] == [
        ("slide 1", "Plan\nBody\na | b", "Plan"), ("slide 1 (speaker notes)", "Say this", "Plan"),
        ("slide 3", "Inside a group", None)]


def test_of_two_versions_of_one_shape_only_one_is_read_and_loose_notes_are_reported() -> None:
    both = ('<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"><mc:Choice>'
            f"{shape('new')}</mc:Choice><mc:Fallback>{shape('old')}</mc:Fallback></mc:AlternateContent>")
    parsed = parse("pptx", pptx((both, ""), ppt__notesSlides__notesSlide9_dot_xml=b"<x/>"))
    assert [unit.text for unit in parsed.units] == ["new"] and parsed.warnings == ["NOT_READ:speaker_notes"]


def test_xlsx_gives_sheet_and_range_and_never_evaluates_a_formula() -> None:
    rows = f'<row r="1">{cell("A1", "Name")}{cell("C1", "Sum")}</row><row r="2">{cell("A2", "x")}' \
           f'{cell("C2", "7", "WEBSERVICE(1)")}</row>'
    parsed = parse("xlsx", xlsx(rows, state="hidden"))
    assert [(anchor_label(unit.anchor), unit.text) for unit in parsed.units] == [
        ("Data!A1:C2", "A1: Name | C1: Sum\nA2: x | C2: 7")]
    assert parsed.warnings == ["FORMULAS_NOT_EVALUATED", "HIDDEN_SHEET_INCLUDED"]


def test_csv_names_the_columns_and_json_gives_paths() -> None:
    assert _labels("csv", b"city,size\nTaipei,2\n") == [("A1:B2", "city | size\ncity: Taipei | size: 2")]
    labels = _labels("json", json.dumps({"a": {"b": [1, "two"]}, "odd key": None}).encode())
    assert labels == [("$", '$.a.b[0]: 1\n$.a.b[1]: two\n$["odd key"]: null')]
    assert _labels("json", b'{"a": {"b": "only"}}') == [("$.a.b", "$.a.b: only")]


BOMB = "<!DOCTYPE x [<!ENTITY a 'aaaa'>]>"


@pytest.mark.parametrize(("kind", "data", "code"), [
    ("text", "中文".encode("big5"), "KNOWLEDGE_ENCODING_UNSUPPORTED"),
    ("text", b"a\0b", "KNOWLEDGE_ENCODING_UNSUPPORTED"),
    ("text", b" \n \n", "KNOWLEDGE_NO_TEXT"),
    ("html", b"<script>only()</script>", "KNOWLEDGE_NO_TEXT"),
    ("json", b"{", "KNOWLEDGE_FILE_MALFORMED"),
    ("json", b"[NaN]", "KNOWLEDGE_FILE_MALFORMED"),
    ("json", b"[" * 100_000, "KNOWLEDGE_FILE_MALFORMED"),
    ("json", b"[" * 200 + b"1" + b"]" * 200, "KNOWLEDGE_EXPANSION_LIMIT"),
    ("csv", b'"open\n', "KNOWLEDGE_FILE_MALFORMED"),
    ("csv", "欄".encode("big5"), "KNOWLEDGE_ENCODING_UNSUPPORTED"),
    ("docx", b"PK\x03\x04 broken", "KNOWLEDGE_FILE_MALFORMED"),
    ("docx", package({"word/document.xml": BOMB + "<a/>"}), "KNOWLEDGE_XML_REFUSED"),
    ("docx", package({"word/document.xml": "<a>"}), "KNOWLEDGE_FILE_MALFORMED"),
    ("docx", xlsx(cell("A1", "x")), "KNOWLEDGE_CONTENT_MISMATCH"),
    ("xlsx", xlsx(cell("bad", "x")), "KNOWLEDGE_FILE_MALFORMED"),
    ("pptx", docx(paragraph("x")), "KNOWLEDGE_CONTENT_MISMATCH"),
    ("pptx", pptx((shape(""), "")), "KNOWLEDGE_NO_TEXT"),
    ("pptx", pptx((shape("x"), ""), ppt__slides__slide1_dot_xml=BOMB + "<a/>"), "KNOWLEDGE_XML_REFUSED"),
    ("pptx", pptx((shape("x"), ""), ppt__slides__slide1_dot_xml=b" " * (65 * 1024 * 1024)), "KNOWLEDGE_EXPANSION_LIMIT"),
    ("pptx", pptx(("<p:sp/>" * 2_100_000, "")), "KNOWLEDGE_EXPANSION_LIMIT"),
    ("xlsx", xlsx(f'<row r="1">{cell("A1", "x")}{cell("A1", "y")}</row>'), "KNOWLEDGE_FILE_MALFORMED"),
    ("pptx", pptx((shape("x"), shape("y")), ppt__notesSlides__notesSlide1_dot_xml="<a>"), "KNOWLEDGE_FILE_MALFORMED"),
    ("docx", package({"word/document.xml": b" " * (65 * 1024 * 1024)}), "KNOWLEDGE_EXPANSION_LIMIT"),
], ids=[f"case{number}" for number in range(23)])
def test_a_hostile_or_damaged_file_gives_one_closed_code(kind: str, data: bytes, code: str) -> None:
    with pytest.raises(ParseRefused) as refused:
        parse(kind, data)
    assert refused.value.code == code


def test_the_cells_and_lines_are_kept_as_they_are_next_to_the_text() -> None:
    data = b'a;b\n\n"x | b: 7";"two\nlines"\n1;\r\n;;\n'
    [unit] = parse("csv", data).units
    assert unit.source == {"separator": ";", "certain": True, "lines": data.decode()}
    many = "k,v\n" + ",,\n\n" + "".join(f'"{number}\n",{"x" * 400}\n' for number in range(50)) + "\n,\n"
    units = parse("csv", many.encode()).units
    assert len(units) > 5 and "".join(unit.source["lines"] for unit in units) == many
    [text] = parse("markdown", b"\n\n  indented\n\n").units
    assert (text.source, text.anchor["line_start"], text.text) == (2, 1, "  indented")
    assert parse("html", b"<p>x</p>").units[0].source is None


@pytest.mark.parametrize(("serial", "style", "shown"), [
    ("45000", 1, ["d", "2023-03-15"]), ("45000.75", 2, ["d", "2023-03-15 18:00:00"]), ("0.5", 3, ["d", "12:00:00"]),
    ("1", 1, ["d", "1900-01-01"]), ("60", 1, ["n", "60"]), ("45000", 0, ["n", "45000"]), ("1.5", 4, ["h", "36:00:00"]),
    ("7", 5, ["n", "7"]), ("-3", 1, ["n", "-3"])])
def test_a_date_is_a_day_and_no_number(serial: str, style: int, shown: list[str]) -> None:
    formats = ('<numFmts><numFmt numFmtId="170" formatCode="yyyy&quot;年&quot;m/d\\ hh:mm"/><numFmt numFmtId="171" formatCode="[h]:mm"/>'
               '<numFmt numFmtId="172" formatCode="[Red]#,##0&quot; days&quot;"/></numFmts>')
    styles = f'<styleSheet {S}>{formats}<cellXfs>' + "".join(
        f'<xf numFmtId="{number}"/>' for number in (0, 14, 170, 20, 171, 172)) + "</cellXfs></styleSheet>"
    data = xlsx(f'<row r="1"><c r="A1" s="{style}"><v>{serial}</v></c></row>', **{"xl__styles_dot_xml": styles})
    [unit] = parse("xlsx", data).units
    assert unit.text == f"A1: {shown[1] if shown[0] == 'h' else serial}" and unit.source["rows"][0][1] == [[1, *shown]]


@pytest.mark.parametrize("source", [5, "x", {}, {"rows": [[1, [[2, "t", "a"], [1, "t", "b"]]]]}, {"rows": [[1, [[1, "z", "a"]]]]},
                                    {"separator": "|", "certain": True, "lines": "a"}, {"separator": ",", "certain": 1, "lines": "a"},
                                    {"separator": ",", "certain": True, "lines": ["a"]}, {"separator": ",", "lines": "a"}])
def test_cells_in_another_shape_are_not_taken_from_the_worker(source: Any) -> None:
    with pytest.raises(KnowledgeError):
        extraction._units([[{"kind": "cells", "range": "A1:A1"}, None, "a", source]])
