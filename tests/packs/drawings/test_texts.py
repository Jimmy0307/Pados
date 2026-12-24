# SPDX-License-Identifier: AGPL-3.0-only
"""Code pages and formatting codes: Big5 and GBK are common in Taiwan and China, and a wrong page is never repaired by a guess."""
from __future__ import annotations

from typing import Any

import pytest

from pados.packs.drawings import texts
from pados.packs.drawings.facts import read_drawing
from tests.packs.drawings import drawing_files as dxf

CHINESE = "功能許可：底板鑽孔"  # the second byte of 功 and 許 in Big5 is a backslash


def _read(value: object, version: str, stated: str | None, page: str = "utf-8", make: Any = dxf.text) -> dict[str, Any]:
    head = dxf.header(version, **({"DWGCODEPAGE": [(3, stated)]} if stated else {}))
    return read_drawing(make(dxf.drawing([dxf.words("1", value, "0" if page == "cp1252" else "圖層")], head=head), page))


@pytest.mark.parametrize(("version", "stated", "page"), [
    ("AC1015", "ANSI_950", "cp950"), ("AC1009", "ansi_950", "cp950"), ("AC1015", "ANSI_936", "gbk"), ("AC1018", "GB2312", "gbk"),
    ("AC1021", "ANSI_950", "utf-8"), ("AC1032", None, "utf-8")])
@pytest.mark.parametrize("make", [dxf.text, dxf.binary])
def test_chinese_is_read_by_the_code_page_that_the_file_states(version: str, stated: str | None, page: str, make: Any) -> None:
    value = CHINESE if page != "gbk" else "功能许可：底板钻孔"
    record = _read(value, version, stated, page, make)
    assert record["texts"][0][5] == value and record["texts"][0][1] == "圖層" and record["notices"] == {}


def test_a_western_page_over_chinese_bytes_is_said_and_not_changed() -> None:
    record = _read(CHINESE.encode("cp950"), "AC1015", "ANSI_1252", "cp950")
    assert record["texts"][0][5] != CHINESE and "Big5" in record["notices"]["CODE_PAGE_DOUBTFUL"]


def test_gbk_in_a_drawing_that_states_big5_is_damaged_and_counted() -> None:
    record = _read("锪平孔".encode("gbk") + b"\x80", "AC1015", "ANSI_950", "gbk")
    assert "\ufffd" in record["texts"][0][5] and record["notices"]["TEXT_DAMAGED"] == 2  # the text and the name of its layer


@pytest.mark.parametrize(("value", "page", "stated", "name"), [
    ("技术要求：钻孔后去毛刺，未注公差按国家标准", "gbk", "ANSI_950", "GBK"), ("技術要求：鑽孔後去毛邊，未注公差依國家標準", "cp950", "ANSI_936", "Big5")])
def test_big5_and_gbk_that_were_mixed_up_are_said(value: str, page: str, stated: str, name: str) -> None:
    assert name in _read(value.encode(page), "AC1015", stated, page)["notices"]["CODE_PAGE_DOUBTFUL"]
    right = {"ANSI_950": "ANSI_936", "ANSI_936": "ANSI_950"}[stated]
    assert _read(value, "AC1015", right, page)["notices"] == {}


def test_utf8_in_an_old_version_and_an_old_page_in_a_new_version() -> None:
    assert _read(CHINESE, "AC1015", "ANSI_1252")["notices"]["CODE_PAGE_DOUBTFUL"] == ["UTF-8"]
    record = _read(CHINESE, "AC1032", "ANSI_950", "cp950")
    assert record["texts"][0][5] == CHINESE and record["notices"] == {"TEXT_BY_CODE_PAGE": 2}


def test_without_a_code_page_only_ascii_is_read() -> None:
    notices = _read(CHINESE, "AC1015", None, "cp950")["notices"]
    assert notices["CODE_PAGE_UNKNOWN"] is True and notices["TEXT_DAMAGED"] == 2


def test_western_signs_raise_no_doubt() -> None:
    assert _read("Ø20 ±0.1 für Gehäuse", "AC1015", "ANSI_1252", "cp1252")["notices"] == {}


@pytest.mark.parametrize(("raw", "plain"), [
    ("%%c20%%p0.1 45%%d %%uA%%u %%%", "Ø20±0.1 45° A %"), ("\\U+00D820", "Ø20"), ("\\M+2A440", "一"), ("%%065", "A"), ("100%", "100%")])
def test_codes_of_a_line(raw: str, plain: str) -> None:
    assert texts.line(raw) == plain


@pytest.mark.parametrize(("raw", "plain"), [
    ("{\\fArial|b0|i0;\\H2.5x;A}\\PB\\~C", "A\nB C"), ("\\S1/2; \\S+0.1^-0.2; \\S3#4;", "1/2 +0.1/-0.2 3/4"), ("\\\\srv \\{x\\}", "\\srv {x}"),
    ("\\A1;\\C1;\\LX\\l", "X"), ("\\Hbroken", "\\Hbroken"), ("a^Ib", "a b"), ("{" * 5000, "")])
def test_codes_of_a_paragraph(raw: str, plain: str) -> None:
    assert texts.paragraph(raw) == plain


def test_a_tolerance_frame_uses_the_signs_of_the_standard() -> None:
    assert texts.frame("{\\Fgdt;j}%%v{\\Fgdt;n}0.1%%vA%%v") == "⌖ | ⌀0.1 | A"


def test_a_long_paragraph_is_joined_before_it_is_decoded() -> None:
    raw = ("鑽" * 200).encode("cp950")
    parts = [(3, raw[:251]), (1, raw[251:])]  # cut in the middle of a character
    head = dxf.header("AC1015", DWGCODEPAGE=[(3, "ANSI_950")])
    record = read_drawing(dxf.text(dxf.drawing([dxf.entity("MTEXT", "1", *dxf.at(0, 0), (40, 2), *parts)], head=head), "cp950"))
    assert record["texts"][0][5] == "鑽" * 200 and record["notices"] == {}
