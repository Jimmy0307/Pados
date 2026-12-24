# SPDX-License-Identifier: AGPL-3.0-only
"""A data summary for the web: one spreadsheet, CSV or pasted table to statistics, frequencies and charts."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any

from pados.packs.statistics import charts
from pados.packs.statistics.describe import (
    CORRELATED_MAX,
    DIFFERENT_MIN,
    PAIRS_MIN,
    ColumnSummary,
    Correlation,
    Group,
    Holds,
    Numbers,
    column_name,
    comparable,
    correlations,
    counts_rows,
    describe,
    groups,
)
from pados.work_kinds.contract import (
    FieldKind,
    InputField,
    Label,
    Outcome,
    OutputFile,
    Runs,
    ToolInput,
    ToolRefused,
    ToolResult,
    WorkKind,
)
from pados.work_kinds.tables import TABLE_INPUTS, Table, check_table, number_rule, read_table
from pados.work_kinds.writing import (
    LANGUAGE,
    csv_file,
    input_notes,
    json_file,
    markdown_table,
    plain,
    source_line,
)

COLUMNS_MAX, CHARTS_MAX, LISTED, VALUES_MAX, VALUE_CHARS = 200, 12, 10, 1000, 200
_CHARTS = tuple(f"chart-{number:02d}.svg" for number in range(1, CHARTS_MAX + 1))
_FIELDS = ("count", "minimum", "q1", "median", "q3", "maximum", "mean", "deviation")
_TEXT: Mapping[str, Mapping[str, Any]] = {
    "zh": {
        "title": "資料摘要", "size": "{rows} 列資料，{columns} 欄。空白儲存格算作缺值；完全空白的列不計入。",
        "numbers": "數值欄", "number_head": ("欄", "個數", "缺值", "不同值", "最小", "第一四分位", "中位數", "第三四分位", "最大", "平均", "標準差"),
        "texts": "文字欄", "text_head": ("欄", "個數", "缺值", "不同值", "最常見", "次數"), "none": "沒有。",
        "notes": "請注意", "mixed": "「{name}」有 {count} 個數值，但也有不是數值的儲存格（第一個在 {cell}），因此當作文字處理，沒有計算平均等數值。",
        "like": "「{name}」有 {count} 個儲存格看起來像數字，但當作文字：{why}（第一個在 {cell}）。",
        "why": {"COMMA": "以逗號作為小數點", "LARGE": "超過 10 的 15 次方，無法精確計算", "ZERO": "以 0 開頭，像是編號", "WIDE": "使用全形或其他文字的數字",
                "SIGN": "數字旁有其他符號，例如 $、% 或 '", "LENGTH": "時間長度，以「時:分:秒」顯示"},
        "counters": "「{name}」只是逐列加一的編號，因此沒有計算相關係數，也沒有圖表。", "cut": "「{name}」有超過 {max} 個字元的值；frequencies.csv 只列出前 {max} 個字元。",
        "empty": "「{name}」沒有任何值。", "dates": "「{name}」有 {count} 個 Excel 日期或時間，以「年-月-日」與「時:分:秒」顯示並當作文字計數。",
        "charts_left": "圖表只包含前 {max} 個適合的欄；另有 {left} 欄沒有圖表。", "values_left": "「{name}」有 {count} 種值，frequencies.csv 只列出最常見的 {max} 種。",
        "correlated_left": "相關係數只計算前 {max} 個適合的數值欄；另有 {left} 欄未計算。",
        "frequency": "次數", "value": "值", "times": "次數", "share": "比例", "more": "（另有 {n} 種值，見 frequencies.csv）",
        "correlation": "相關", "pair": ("欄", "欄", "成對的列數", "Pearson r"),
        "correlation_note": "只計算至少有 {pairs} 列成對數值、且兩欄都有至少 {different} 種不同值的欄位；像列號的欄不計算。相關不代表因果，也只反映直線關係。",
        "no_correlation": "沒有符合條件的欄位組合。", "strongest": "只列出最強的 {n} 組，全部見 correlation.csv。",
        "group": "依「{name}」分組", "group_head": ("組", "列數", "欄", "個數", "平均", "中位數", "最小", "最大", "標準差"), "blank": "（空白）",
        "charts": "圖表", "other": "其他", "bar": "各值的次數，共 {n} 個", "bins": "各區間的個數（含左不含右），共 {n} 個",
        "method": "方法與輸入", "how": "四分位數以相鄰值內插（同 Excel QUARTILE.INC）；標準差為樣本標準差（n-1，同 STDEV.S）。個數、最小、最大與四分位數都是完整的數值；平均與標準差在本報告中四捨五入，完整數值見 columns.csv 與 summary.json。這是描述，不是推論或預測。",
        "input": "輸入"},
    "en": {
        "title": "Data summary", "size": "{rows} rows of data, {columns} columns. An empty cell counts as missing; rows that are "
        "completely empty are not counted.",
        "numbers": "Columns with numbers", "number_head": ("Column", "Count", "Missing", "Distinct", "Min", "Q1", "Median", "Q3",
                                                           "Max", "Mean", "Std. dev."),
        "texts": "Columns with text", "text_head": ("Column", "Count", "Missing", "Distinct", "Most common", "Times"),
        "none": "None.", "notes": "Please note",
        "mixed": "\"{name}\" has {count} numbers, but also cells that are not a number (the first is {cell}). It is treated as "
                 "text, without a mean or other numbers.",
        "like": "\"{name}\" has {count} cells that look like numbers but were read as text: {why} (the first is {cell}).",
        "why": {"COMMA": "a decimal comma", "LARGE": "above 10 to the power 15, too large to compute exactly",
                "ZERO": "a leading zero, as in a code", "WIDE": "full-width or other digits",
                "SIGN": "a sign beside the digits, such as $, % or '", "LENGTH": "a length of time, shown as hours:minutes:seconds"},
        "counters": "\"{name}\" only numbers the rows, so it has no correlation and no chart.",
        "cut": "\"{name}\" has values longer than {max} characters; frequencies.csv lists the first {max} characters of them.",
        "empty": "\"{name}\" has no value at all.", "dates": "\"{name}\" has {count} Excel "
        "dates or times. They are shown as year-month-day and hours:minutes:seconds and counted as text.",
        "charts_left": "Charts cover the first {max} suitable columns; {left} more have no chart.",
        "values_left": "\"{name}\" has {count} different values; frequencies.csv lists the {max} most common.",
        "correlated_left": "Correlation covers the first {max} suitable columns; {left} more are not included.",
        "frequency": "Frequencies", "value": "Value", "times": "Times", "share": "Share",
        "more": "({n} more values in frequencies.csv)", "correlation": "Correlation", "pair": ("Column", "Column", "Rows with "
                                                                                            "both", "Pearson r"),
        "correlation_note": "Only for columns with at least {pairs} rows that have both numbers and at least {different} "
        "different values in each; a column that only numbers the rows is left out. Correlation is not cause, and shows "
        "straight-line relations only.",
        "no_correlation": "No pair of columns meets this.", "strongest": "The {n} strongest pairs; all are in correlation.csv.",
        "group": "Grouped by \"{name}\"", "group_head": ("Group", "Rows", "Column", "Count", "Mean", "Median", "Min", "Max",
                                                         "Std. dev."), "blank": "(empty)",
        "charts": "Charts", "other": "Other", "bar": "Times each value occurs, {n} in total",
        "bins": "Values in each interval (left edge included, right edge not), {n} in total",
        "method": "Method and input", "how": "Quartiles interpolate between neighbours (as QUARTILE.INC in Excel); the standard "
        "deviation is that of a sample (n-1, as STDEV.S). Counts, minimum, maximum and quartiles are given in full; mean and "
        "standard deviation are rounded in this report and in full in columns.csv and summary.json. This describes the data; it is no inference and no forecast.", "input": "Input"}}


def exact(value: Any) -> int | float | None:
    """A whole number with all its digits, any other with the 17 digits that a double holds."""
    if value is None:
        return None
    return int(value) if Fraction(value).denominator == 1 else float(value)


def in_full(value: Any) -> str:
    """The same digits as in the CSV and JSON files."""
    return "" if value is None else str(exact(value))


def shown(value: Any) -> str:
    """Rounded, for a mean, a deviation or a correlation."""
    if value is None:
        return ""
    number = float(value)
    if Fraction(value).denominator == 1:
        return str(int(value))
    text = f"{number:.4f}" if abs(number) >= 0.01 or not number else f"{number:.4g}"
    return text.rstrip("0").rstrip(".") if "." in text and "e" not in text else text


_REPORTED: Mapping[str, Any] = {"mean": shown, "deviation": shown}


def _numbers(found: Numbers | None) -> dict[str, Any]:
    return {name: None for name in _FIELDS} if found is None else {
        "count": found.count, **{name: exact(getattr(found, name)) for name in _FIELDS[1:]}}


def _column_record(item: ColumnSummary) -> dict[str, Any]:
    return {"name": item.name, "holds": item.holds.value, "count": item.count, "missing": item.missing,
            "distinct": item.distinct, "numbers": _numbers(item.numbers) if item.numbers else None}


def _notes(columns: Sequence[ColumnSummary], table: Table, text: Mapping[str, Any], drawn: int) -> list[str]:
    notes = [text["mixed"].format(name=item.name, count=item.odd_numbers, cell=item.odd_cell)
             for item in columns if item.odd_cell]
    notes += [text["empty"].format(name=item.name) for item in columns if item.holds is Holds.NOTHING]
    notes += [text["values_left"].format(name=item.name, count=item.distinct, max=VALUES_MAX) for item in columns
              if item.holds is Holds.TEXT and item.distinct > VALUES_MAX]
    for item in columns:
        notes += [text["like"].format(name=item.name, count=count, why=text["why"][why], cell=cell)
                  for why, count, cell in item.like_numbers]
        if item.dates:
            notes.append(text["dates"].format(name=item.name, count=item.dates))
        if item.holds is Holds.NUMBERS and item.distinct >= DIFFERENT_MIN and counts_rows(item.values):
            notes.append(text["counters"].format(name=item.name))
        if item.holds is Holds.TEXT and any(len(value) > VALUE_CHARS for value, _ in item.frequencies[:VALUES_MAX]):
            notes.append(text["cut"].format(name=item.name, max=VALUE_CHARS))
    if drawn > CHARTS_MAX:
        notes.append(text["charts_left"].format(max=CHARTS_MAX, left=drawn - CHARTS_MAX))
    if (usable := len(comparable(columns))) > CORRELATED_MAX:
        notes.append(text["correlated_left"].format(max=CORRELATED_MAX, left=usable - CORRELATED_MAX))
    return notes


def _column_tables(columns: Sequence[ColumnSummary], text: Mapping[str, Any]) -> list[str]:
    number_rows = [(item.name, item.count, item.missing, item.distinct, *(_REPORTED.get(name, in_full)(getattr(item.numbers, name)) for name in _FIELDS[1:]))
                   for item in columns if item.numbers]
    text_rows = [(item.name, item.count, item.missing, item.distinct, *(item.frequencies[0]))
                 for item in columns if item.holds is Holds.TEXT]
    return [f"## {text['numbers']}", "", *(markdown_table(text["number_head"], number_rows) if number_rows else [text["none"], ""]),
            f"## {text['texts']}", "", *(markdown_table(text["text_head"], text_rows) if text_rows else [text["none"], ""])]


def _frequency_tables(columns: Sequence[ColumnSummary], text: Mapping[str, Any]) -> list[str]:
    lines = []
    for item in columns:
        if item.holds is Holds.TEXT and charts.worth_a_chart(item):
            rows = [(value, count, f"{100 * count / item.count:.1f}%") for value, count in item.frequencies[:LISTED]]
            more = [text["more"].format(n=item.distinct - LISTED), ""] if item.distinct > LISTED else []
            lines += [f"### {plain(item.name)}", "", *markdown_table((text["value"], text["times"], text["share"]), rows), *more]
    return [f"## {text['frequency']}", "", *lines] if lines else []


def _correlation_part(found: Sequence[Correlation], text: Mapping[str, Any]) -> list[str]:
    strongest = sorted(found, key=lambda item: -abs(item.r))[:LISTED]
    rows = [(item.first, item.second, item.rows, f"{item.r:.3f}") for item in strongest]
    return [f"## {text['correlation']}", "", text["correlation_note"].format(pairs=PAIRS_MIN, different=DIFFERENT_MIN), "",
            *(markdown_table(text["pair"], rows) if rows else [text["no_correlation"], ""]),
            *([text["strongest"].format(n=LISTED), ""] if len(found) > LISTED else [])]


def _group_rows(found: Sequence[Group], text: Mapping[str, Any], reported: Mapping[str, Any]) -> list[tuple[object, ...]]:
    return [(group.name or text["blank"], group.rows, name, *((values.count, *(reported.get(field, exact)(getattr(values, field)) for field in (
        "mean", "median", "minimum", "maximum", "deviation"))) if values else (0, "", "", "", "", "")))
        for group in found for name, values in group.numbers or (("", None),)]


def _draw(columns: Sequence[ColumnSummary], text: Mapping[str, Any]) -> dict[str, bytes]:
    chosen = [item for item in columns if charts.worth_a_chart(item)][:CHARTS_MAX]
    return {name: charts.histogram(item, text["bins"].format(n=item.count)) if item.numbers
            else charts.bars(item, text["bar"].format(n=item.count), text["other"])
            for name, item in zip(_CHARTS, chosen, strict=False)}


def _tables(columns: Sequence[ColumnSummary], pairs: Sequence[Correlation], found: Sequence[Group],
            text: Mapping[str, Any]) -> dict[str, bytes]:
    files = {"columns.csv": csv_file([("column", "holds", "missing", "distinct", *_FIELDS), *(
        (item.name, item.holds.value, item.missing, item.distinct,
         *("" if value is None else value for value in {**_numbers(item.numbers), "count": item.count}.values()))
        for item in columns)]),
        "frequencies.csv": csv_file([("column", "value", "times"), *(
            (item.name, value if len(value) <= VALUE_CHARS else f"{value[:VALUE_CHARS]}…", count)
            for item in columns if item.holds is Holds.TEXT for value, count in item.frequencies[:VALUES_MAX])])}
    if pairs:
        files["correlation.csv"] = csv_file([("first", "second", "rows", "pearson_r"),
                                             *((item.first, item.second, item.rows, exact(item.r)) for item in pairs)])
    if found:
        files["groups.csv"] = csv_file([("group", "rows", "column", "count", "mean", "median", "minimum", "maximum",
                                         "deviation"), *(tuple("" if cell is None else cell for cell in row)
                                                         for row in _group_rows(found, text, {}))])
    return files


def _by(table: Table, values: Mapping[str, Any]) -> int | None:
    if len(table.header) > COLUMNS_MAX:
        raise ToolRefused("TABLE_TOO_LARGE", str(COLUMNS_MAX))
    name = str(values.get("group_by") or "")
    return table.column(name) if name else None


def _check(values: Mapping[str, Any]) -> None:
    table = check_table(values)
    if table is not None:
        _by(table, values)


def _report(title: str, table: Table, columns: Sequence[ColumnSummary], pairs: Sequence[Correlation],
            grouped: tuple[str, Sequence[Group]] | None, pictures: Sequence[str], notes: Sequence[str], language: str) -> bytes:
    text = _TEXT[language]
    lines = [f"# {text['title']}: {plain(title)}", "", text["size"].format(rows=len(table.rows), columns=len(columns)), ""]
    if notes:
        lines += [f"## {text['notes']}", "", *(f"- {plain(note)}" for note in notes), ""]
    lines += [*_column_tables(columns, text), *_frequency_tables(columns, text)]
    if grouped:
        lines += [f"## {text['group'].format(name=plain(grouped[0]))}", "",
                  *markdown_table(text["group_head"], _group_rows(grouped[1], text, _REPORTED))]
    lines += _correlation_part(pairs, text)
    if pictures:
        names = [item.name for item in columns if charts.worth_a_chart(item)]
        lines += [f"## {text['charts']}", "",
                  *(f"- `{file}`: {plain(name)}" for file, name in zip(pictures, names, strict=False)), ""]
    lines += [f"## {text['method']}", "", text["how"], "", number_rule(table.marks, language), "", f"- {text['input']}: {source_line(table.source, language)}",
              *(f"- {plain(note)}" for note in input_notes(table.source, language)), ""]
    return "\n".join(lines).encode("utf-8")


def _record(table: Table, columns: Sequence[ColumnSummary], pairs: Sequence[Correlation],
            grouped: tuple[str, Sequence[Group]] | None, notes: Sequence[str]) -> bytes:
    name, found = grouped or (None, ())
    return json_file({
        "schema": "pados.data-summary.v1", "input": dict(table.source), "number_rule": number_rule(table.marks, "en"), "rows": len(table.rows), "notes": list(notes),
        "columns": [_column_record(item) for item in columns],
        "correlations": [{"first": item.first, "second": item.second, "rows": item.rows, "pearson_r": exact(item.r)}
                         for item in pairs],
        "group_by": name, "groups": [{"name": item.name, "rows": item.rows,
                                      "columns": {key: _numbers(values) for key, values in item.numbers}} for item in found]})


def summarize(given: ToolInput) -> ToolResult:
    language = str(given.values.get("language") or "zh")
    text = _TEXT[language]
    table = read_table(given)
    by = _by(table, given.values)
    columns = [describe(table, index) for index in range(len(table.header))]
    pairs = correlations(columns)
    grouped = (column_name(table, by), groups(table, columns, by)) if by is not None else None
    pictures = _draw(columns, text)
    notes = _notes(columns, table, text, sum(map(charts.worth_a_chart, columns)))
    files = {"summary.md": _report(given.title, table, columns, pairs, grouped, list(pictures), notes, language),
             "summary.json": _record(table, columns, pairs, grouped, notes),
             **_tables(columns, pairs, grouped[1] if grouped else (), text), **pictures}
    return ToolResult(Outcome.COMPLETE, files, {
        "rows": len(table.rows), "columns": len(columns), "missing": sum(item.missing for item in columns),
        "charts": len(pictures), "notes": len(notes)})


WORK_KINDS = (
    WorkKind(
        "DATA_SUMMARY", "4", Label("資料摘要與圖表", "Data summary with charts"),
        Label("計算一個表格中每一欄的個數、缺值、平均、中位數、四分位數與次數，可依一欄分組，並附上簡單圖表。",
              "Counts, missing values, mean, median, quartiles and frequencies for every column of one table, grouped by a "
              "column if you like, with simple charts."), Runs.TOOL,
        inputs=(*TABLE_INPUTS,
                InputField("group_by", FieldKind.TEXT, Label("依哪一欄分組", "Column to group by"), 100,
                           Label("選填。請寫出欄位名稱。", "Optional. Write the name of the column."), required=False), LANGUAGE),
        outputs=(OutputFile("summary.md", "text/markdown", Label("摘要報告", "Report")),
                 OutputFile("columns.csv", "text/csv", Label("各欄統計", "Statistics of the columns")),
                 OutputFile("frequencies.csv", "text/csv", Label("次數表", "Frequencies")),
                 OutputFile("groups.csv", "text/csv", Label("分組統計", "Statistics of the groups"), always=False),
                 OutputFile("correlation.csv", "text/csv", Label("相關係數", "Correlation"), always=False),
                 *(OutputFile(name, "image/svg+xml", Label(f"圖表 {number}", f"Chart {number}"), always=False)
                   for number, name in enumerate(_CHARTS, start=1)),
                 OutputFile("summary.json", "application/json", Label("完整結果", "Full result"))),
        tool=summarize, timeout_seconds=300, check=_check),
)
