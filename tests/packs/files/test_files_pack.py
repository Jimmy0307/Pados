# SPDX-License-Identifier: AGPL-3.0-only
"""The files pack: correct reading, refusal of hostile input, and execution only through the governed executor."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "capability"))
from fabric_support import OPERATOR, fabric, template  # noqa: E402

from pados.capability.executor import ExecutionStatus  # noqa: E402
from pados.capability.pack import register_pack  # noqa: E402
from pados.capability.planner import PlanStatus  # noqa: E402
from pados.capability.task import TaskInput  # noqa: E402
from pados.enterprise.classification import DataClassification  # noqa: E402
from pados.packs.files import office, pack  # noqa: E402
from pados.packs.files.code import read_diff, read_python  # noqa: E402
from pados.packs.files.errors import ReadError  # noqa: E402

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
P = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
OFFICE = "application/vnd.openxmlformats-officedocument"


def _zip(**parts: str | bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in parts.items():
            archive.writestr(name.replace("__", "/").replace("_xml", ".xml").replace("_bin", ".bin"), body)
    return buffer.getvalue()


def _rels(*targets: str) -> str:
    items = "".join(f'<Relationship Id="r{number}" Target="{target}"/>' for number, target in enumerate(targets, 1))
    return f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{items}</Relationships>'


def _docx(body: str, **more: str | bytes) -> bytes:
    return _zip(word__document_xml=f'<?xml version="1.0" encoding="UTF-8"?><w:document {W}><w:body>{body}</w:body></w:document>', **more)


def test_word_text_tables_and_what_was_left_out() -> None:
    document = _docx('<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>標題</w:t></w:r></w:p>'
                     '<w:p><w:r><w:t>kept</w:t></w:r><w:del><w:r><w:delText>removed</w:delText></w:r></w:del></w:p>'
                     '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc><w:tc><w:p/></w:tc></w:tr></w:tbl>'
                     '<w:sdt><w:sdtContent><w:p><w:r><w:t>in control</w:t></w:r></w:p></w:sdtContent></w:sdt>',
                     word__comments_xml="<x/>", word__vbaProject_bin=b"macro")
    result = office.read_office(document, OFFICE)
    assert result["blocks"] == [{"at": "block 1", "text": "標題", "style": "Heading1"}, {"at": "block 2", "text": "kept", "style": ""},
                                {"at": "block 3", "rows": [["a", ""]]}, {"at": "block 4", "text": "in control", "style": ""}]
    assert result["not_read"] == ["comments", "macros"]


def test_excel_values_formulas_and_hidden_sheets() -> None:
    parts: dict[str, str | bytes] = {
        "xl__workbook_xml": f'<workbook {S} {R}><sheets><sheet name="Data" r:id="r1"/><sheet name="Old" state="hidden" r:id="r2"/>'
                            "</sheets></workbook>",
        "xl___rels__workbook_xml.rels": _rels("worksheets/sheet1.xml", "/xl/worksheets/sheet2.xml", "sharedStrings.xml"),
        "xl__sharedStrings_xml": f"<sst {S}><si><t>東京</t><rPh><t>トウキョウ</t></rPh></si></sst>",
        "xl__worksheets__sheet1_xml": f'<worksheet {S}><sheetData><row><c r="A1" t="s"><v>0</v></c><c r="B1"><f>1+1</f><v>2</v></c>'
                                      '<c r="C1" s="3"/></row></sheetData></worksheet>',
        "xl__worksheets__sheet2_xml": f"<worksheet {S}><sheetData/></worksheet>"}
    result = office.read_office(_zip(**parts), OFFICE)
    assert result["sheets"] == [
        {"sheet": "Data", "hidden": False, "cells": [{"at": "A1", "value": "東京", "type": "text"},
                                                    {"at": "B1", "value": "2", "type": "number", "formula": "1+1"}],
         "merged": [], "hidden_rows": [], "hidden_columns": []},
        {"sheet": "Old", "hidden": True, "cells": [], "merged": [], "hidden_rows": [], "hidden_columns": []}]


def test_slides_come_in_presentation_order() -> None:
    def slide(text: str) -> str:
        return f"<p:sld {P}><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:sld>"

    parts: dict[str, str | bytes] = {
        "ppt__presentation_xml": f'<p:presentation {P} {R}><p:sldIdLst><p:sldId r:id="r2"/><p:sldId r:id="r1"/></p:sldIdLst></p:presentation>',
        "ppt___rels__presentation_xml.rels": _rels("slides/slide1.xml", "slides/slide2.xml"),
        "ppt__slides__slide1_xml": slide("first file"), "ppt__slides__slide2_xml": slide("second file")}
    assert [item["text"] for item in office.read_office(_zip(**parts), OFFICE)["blocks"]] == ["second file", "first file"]


def test_csv_keeps_quoted_separators_and_never_guesses_an_encoding() -> None:
    assert office.read_office('a;"b;c"\r\n1;2\r\n'.encode("utf-8-sig"), "text/csv")["rows"] == [["a", "b;c"], ["1", "2"]]
    with pytest.raises(ReadError, match="^TABLE_ENCODING_UNSUPPORTED$"):
        office.read_office("名稱,值".encode("big5"), "text/csv")


BOMB = '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>'


@pytest.mark.parametrize(("data", "code"), [
    (b"\xd0\xcf\x11\xe0 old or encrypted", "OFFICE_FORMAT_UNSUPPORTED"),
    (_zip(readme_xml="<x/>"), "OFFICE_FORMAT_UNSUPPORTED"),
    (_zip(word__document_xml=f"{BOMB}<x>&b;</x>"), "OFFICE_XML_REFUSED"),
    (_zip(word__document_xml=f"{BOMB}<x>&b;</x>".encode("utf-16")), "OFFICE_XML_REFUSED"),
    (_zip(word__document_xml=b'<?xml version="1.0" encoding="cp037"?>' + f"{BOMB}<x/>".encode("cp037")), "OFFICE_XML_REFUSED"),
    (_docx("<w:p>"), "OFFICE_FILE_DAMAGED"),
    (_docx("<w:p/>")[:-40], "OFFICE_FORMAT_UNSUPPORTED"),
])
def test_hostile_or_damaged_office_files_are_refused(data: bytes, code: str) -> None:
    with pytest.raises(ReadError, match=f"^{code}$"):
        office.read_office(data, OFFICE)


def test_a_zip_bomb_stops_at_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(office, "MAX_PART_BYTES", 100_000)
    bomb = _docx("<w:p/>" * 1_000_000)
    assert len(bomb) < 100_000
    with pytest.raises(ReadError, match="^FILES_INPUT_TOO_LARGE$"):
        office.read_office(bomb, OFFICE)


def test_python_symbols_without_running_the_file() -> None:
    result = read_python(b'import os\nfrom .a import b\nraise SystemExit\nclass C:\n    async def m(self):\n        "doc"\n'
                         b"        os.path.join(b())()\n", "text/x-python")
    assert [(item["name"], item["kind"], item["line"], item["documented"]) for item in result["symbols"]] == [
        ("C", "class", 4, False), ("C.m", "async function", 5, True)]
    assert [(item["module"], item["name"]) for item in result["imports"]] == [("os", None), (".a", "b")]
    assert [(item["target"], item["in"]) for item in result["calls"]] == [(None, "C.m"), ("os.path.join", "C.m"), ("b", "C.m")]


@pytest.mark.parametrize("source", [b"def (", b"\0", b"(" * 5000, b"x = " + b"-" * 200_000 + b"1", b"# coding: nope\n"],
                         ids=["syntax", "nul", "nested", "deep", "encoding"])
def test_unparseable_python_is_a_closed_failure(source: bytes) -> None:
    with pytest.raises(ReadError, match="^CODE_NOT_PARSEABLE$"):
        read_python(source, "text/x-python")


def _git(root: Path, *argv: str) -> bytes:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *argv],
                          cwd=root, check=True, capture_output=True).stdout


def test_diff_facts_match_a_real_git_diff(tmp_path: Path) -> None:
    _git(tmp_path, "init", "--quiet")
    (tmp_path / "old name.txt").write_text("same\n" * 20, "utf-8")
    (tmp_path / "edit.txt").write_text("-- a/decoy\none\n", "utf-8")
    (tmp_path / "gone.txt").write_text("x\n", "utf-8")
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "commit", "--quiet", "-m", "base")
    (tmp_path / "old name.txt").rename(tmp_path / "new name.txt")
    (tmp_path / "edit.txt").write_text("++ b/decoy\none\ntwo", "utf-8")
    (tmp_path / "gone.txt").unlink()
    (tmp_path / "中文 b.txt").write_text("1\n2\n", "utf-8")
    (tmp_path / "raw.bin").write_bytes(b"\0\1")
    (tmp_path / "empty.txt").touch()
    _git(tmp_path, "add", "--all")
    facts = read_diff(_git(tmp_path, "diff", "--cached", "--find-renames"), "text/x-diff")
    found = {item["path"]: (item["change"], item["added"], item["removed"], item["binary"]) for item in facts["files"]}
    assert found == {"new name.txt": ("renamed", 0, 0, False), "edit.txt": ("modified", 2, 1, False), "gone.txt": ("deleted", 0, 1, False),
                     "中文 b.txt": ("added", 2, 0, False), "raw.bin": ("added", 0, 0, True), "empty.txt": ("added", 0, 0, False)}
    assert (facts["added"], facts["removed"]) == (4, 2)


@pytest.mark.parametrize("text", ["hello", "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,5 +1,5 @@\n a\n"])
def test_text_that_is_not_a_complete_diff_is_refused(text: str) -> None:
    with pytest.raises(ReadError, match="^DIFF_MALFORMED$"):
        read_diff(text.encode(), "text/x-diff")


def _task(fab: Any, reader: pack.Reader, data: bytes) -> Any:
    fab.schemas.register(reader.output_contract, reader.checker_id, pack.checker(reader))
    fab.templates.register(template(reader.name, [{"stage_id": "read", "capability_id": reader.capability_id,
                                                   "inputs": [{"source": "TASK_INPUT", "name": "file"}]}]))
    source = fab.artifact(data, DataClassification.INTERNAL)
    return fab.task(task_type=reader.name, classification=DataClassification.INTERNAL, required_outputs=(reader.output_contract,),
                    inputs=(TaskInput(name="file", ref=source, project_id="proj-a", classification=DataClassification.INTERNAL),))


@pytest.mark.parametrize(("reader", "data"), [(pack.READERS[0], _docx("<w:p><w:r><w:t>hi</w:t></w:r></w:p>")),
                                              (pack.READERS[1], b"import os\n"), (pack.READERS[2], b"\n")], ids=["office", "python", "diff"])
def test_a_reader_runs_only_when_registered_and_granted(tmp_path: Path, reader: pack.Reader, data: bytes) -> None:
    fab = fabric(tmp_path)
    register_pack(fab.registry, pack.MANIFEST, pack.adapters(), operator=OPERATOR)
    task = _task(fab, reader, data)
    assert fab.planner().plan(task).status is not PlanStatus.FEASIBLE  # installed is not authorized
    fab.grants.grant(reader.capability_id)
    planned = fab.planner().plan(task)
    assert planned.status is PlanStatus.FEASIBLE
    result = fab.executor().execute(planned, task)
    assert result.status is ExecutionStatus.COMPLETED


def test_the_schema_check_refuses_an_altered_record() -> None:
    from pados.capability.artifacts import ArtifactRef

    reader = pack.READERS[1]
    record = {**read_python(b"x=1", ""), "schema": reader.output_contract, "input_sha256": "0" * 64}
    good = pack._canonical(record)
    ref = ArtifactRef(sha256="0" * 64, media_type="application/json", size_bytes=len(good), kind=reader.name)
    valid = pack.checker(reader)
    assert valid([(ref, good)]) and not valid([(ref, json.dumps(record, indent=1).encode())])
    assert not valid([(ref, pack._canonical({key: value for key, value in record.items() if key != "calls"}))])
