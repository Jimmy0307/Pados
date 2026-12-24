# SPDX-License-Identifier: AGPL-3.0-only
"""The data summary against the standard library, published figures and tables with awkward cells."""
from __future__ import annotations

import csv
import io
import json
import statistics
from fractions import Fraction
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from pados.packs.statistics import charts
from pados.work_kinds import inputs
from pados.work_kinds.contract import Document, Outcome, ToolRefused, ToolResult
from pados.work_kinds.inputs import InputRefused
from tests.work_kinds.test_work_kinds import document, given, kind

# Anscombe (1973), first set: mean of x 9, sample variance 11, mean of y 7.50, correlation 0.816.
ANSCOMBE = [(10, 8.04), (8, 6.95), (13, 7.58), (9, 8.81), (11, 8.33), (14, 9.96), (6, 7.24), (4, 4.26), (12, 10.84), (7, 4.82),
            (5, 5.68)]
SHOP = "地區,銷售,備註\n北,10,a\n南,20,\n北,30,b\n南,,c\n,5,d"


def run(*documents: Document, **values: Any) -> ToolResult:
    typed = {"language": "en", **values}
    tool = kind("DATA_SUMMARY").tool
    assert tool is not None
    return tool(given("document", *documents, **(typed if documents else inputs.clean(kind("DATA_SUMMARY"), typed))))


def record(found: ToolResult) -> dict[str, Any]:
    return dict(json.loads(found.files["summary.json"]))


def test_numbers_equal_the_published_example_and_the_standard_library() -> None:
    found = run(table="x,y\n" + "\n".join(f"{x},{y}" for x, y in ANSCOMBE))
    x, y = (item["numbers"] for item in record(found)["columns"])
    assert found.outcome is Outcome.COMPLETE and x["mean"] == 9 and round(x["deviation"] ** 2, 9) == 11
    assert round(y["mean"], 2) == 7.5 and round(record(found)["correlations"][0]["pearson_r"], 3) == 0.816
    values = [value for _, value in ANSCOMBE]
    assert [y["q1"], y["median"], y["q3"]] == pytest.approx(statistics.quantiles(values, n=4, method="inclusive"))
    assert y["deviation"] == pytest.approx(statistics.stdev(values))


def test_missing_cells_and_groups_are_counted() -> None:
    found = run(table=SHOP, group_by="地區", language="zh")
    region, sales, _ = record(found)["columns"]
    assert (region["missing"], region["distinct"], sales["missing"], sales["numbers"]["mean"]) == (1, 2, 1, 16.25)
    rows = list(csv.reader(io.StringIO(found.files["groups.csv"].decode("utf-8-sig"))))
    assert [row[:5] for row in rows[1:]] == [["北", "2", "銷售", "2", "20"], ["南", "2", "銷售", "1", "20"],
                                             ["（空白）", "1", "銷售", "1", "5"]]
    assert "correlation.csv" not in found.files and "沒有符合條件" in found.files["summary.md"].decode()


def test_a_column_with_a_stray_word_is_not_averaged_and_says_where() -> None:
    found = run(table="id,price\n1,10\n2,n/a\n3,30")
    assert record(found)["columns"][1]["numbers"] is None and record(found)["columns"][1]["holds"] == "TEXT"
    assert "the first is B3" in found.files["summary.md"].decode()


@pytest.mark.parametrize(("cell", "value"), [("1,234.5", 1234.5), ("-0.5", -0.5), ("1e3", 1000), (".5", 0.5), ("+7", 7)])
def test_ways_to_write_a_number(cell: str, value: float) -> None:
    assert record(run(table=f"a\tb\n1\t{cell}"))["columns"][1]["numbers"]["mean"] == value


@pytest.mark.parametrize("cell", ["1,23", "12%", "1.2.3", "e5", "-", "0x10", "١٢", "9" * 30, "1e99"])
def test_what_is_not_a_number_stays_text(cell: str) -> None:
    assert record(run(table=f"a\tb\n1\t{cell}"))["columns"][1]["holds"] == "TEXT"


def test_correlation_only_where_it_can_mean_something() -> None:
    few = run(table="a,b\n" + "\n".join(f"{n * n},{n * 3}" for n in range(9)))
    counter = run(table="no,b,flag\n" + "\n".join(f"{n},{n * n},{n % 2}" for n in range(1, 30)))
    assert record(few)["correlations"] == [] == record(counter)["correlations"]


def test_charts_are_static_and_hold_every_value() -> None:
    found = run(table="kind\tn\n<script>alert(1)</script>\t1\n<script>alert(1)</script>\t2\nx\"&'\t9.5\nx\"&'\t10")
    pictures = {name: data for name, data in found.files.items() if name.endswith(".svg")}
    assert sorted(pictures) == ["chart-01.svg", "chart-02.svg"]
    for data in pictures.values():
        root = ET.fromstring(data)
        tags = {str(item.tag).rpartition("}")[2] for item in root.iter()}
        assert tags <= {"svg", "title", "desc", "rect", "line", "text"}
        assert not [name for item in root.iter() for name in item.attrib if name.startswith("on") or "href" in name]
    assert sum(int(part.rpartition(": ")[2]) for part in str(ET.fromstring(pictures["chart-02.svg"]).findtext(
        "{http://www.w3.org/2000/svg}desc")).split("; ")) == 4


def test_the_highest_value_is_in_the_last_interval() -> None:
    values = [Fraction(n, 7) for n in range(200)]
    bins = charts.bins_of(values)
    assert sum(count for _, _, count in bins) == 200 and bins[0][0] <= values[0] and values[-1] < bins[-1][1]
    assert len(bins) <= charts.BARS_MAX + 1


def test_refusals() -> None:
    for values, message in (({"table": "a,b\n1,2", "group_by": "c"}, "TABLE_COLUMN_NOT_FOUND: c"), ({"table": "a"}, "TABLE_TOO_FEW"),
                            ({}, "TABLE_MISSING")):
        with pytest.raises(InputRefused, match=message):
            run(**values)
    with pytest.raises(ToolRefused, match="TABLE_TOO_MANY_GROUPS"):
        run(table="a,b\n" + "\n".join(f"g{n},1" for n in range(60)), group_by="a")
    with pytest.raises(ToolRefused, match="TABLE_SEPARATOR_NOT_CERTAIN"):
        run(document("t.csv", "a;b,c\n1;2,3\n"))


def test_same_bytes_every_time() -> None:
    assert run(table=SHOP) == run(table=SHOP)


def test_numbers_are_written_with_all_their_digits_and_the_files_agree() -> None:
    found = run(table="n,d\n123456789012345,0.1234567890123\n123456789012346,0.2")
    whole, part = (item["numbers"] for item in record(found)["columns"])
    assert (whole["minimum"], whole["maximum"], part["minimum"]) == (123456789012345, 123456789012346, 0.1234567890123)
    columns, report = found.files["columns.csv"].decode(), found.files["summary.md"].decode()
    for value in ("123456789012345", "123456789012346", "0.1234567890123"):
        assert value in columns and value in report


@pytest.mark.parametrize(("cell", "why"), [("0,5", "decimal comma"), ("１２", "full-width"), ("9" * 17, "power 15"), ("007", "leading zero")])
def test_a_text_that_looks_like_a_number_is_named(cell: str, why: str) -> None:
    report = run(table=f"a\tb\nx\t{cell}").files["summary.md"].decode()
    assert why in report and "the first is B2" in report


def test_row_numbers_cut_texts_and_the_number_rule_are_named() -> None:
    lines = "\n".join(f"{n},{n * n % 7},{'x' * 201 if n == 3 else 'y'}" for n in range(1, 15))
    report = run(table=f"no,value,words\n{lines}").files["summary.md"].decode()
    assert '"no" only numbers the rows' in report and "longer than 200 characters" in report
    assert "a comma counts only between groups of three digits" in report
