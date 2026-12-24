# SPDX-License-Identifier: AGPL-3.0-only
"""What the three decision kinds share: a person's table as a ``Dataset``, closed refusals and the report frame.

The algorithms accept short ASCII names only. A person's names of any language are replaced by ``c1``, ``o1`` ... for
the calculation and put back afterwards, so the calculation never depends on them.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from pados.packs.algorithms.contracts import DATASET_SCHEMA, AlgorithmError, Dataset, dataset_hash, validated
from pados.packs.algorithms.registry import AlgorithmSpec
from pados.work_kinds.contract import ToolRefused
from pados.work_kinds.tables import Table, number_rule
from pados.work_kinds.writing import input_notes, json_file, markdown_table, plain, source_line

RESULT_SCHEMA = "pados.decision-report.v1"
SHOWN = 4  # decimals in the report; the JSON file has all of them
_REFUSALS = {
    "DEMATEL_DIAGONAL_NOT_ZERO": "MATRIX_DIAGONAL_NOT_ZERO", "FCM_SELF_LOOP_NOT_ALLOWED": "MATRIX_DIAGONAL_NOT_ZERO",
    "DEMATEL_ZERO_MATRIX": "MATRIX_ALL_ZERO", "DEMATEL_MATRIX_SINGULAR": "DEMATEL_HAS_NO_SOLUTION",
    "DEMATEL_VALUE_PRECISION_EXCEEDED": "TABLE_VALUE_TOO_PRECISE", "FCM_INITIAL_STATE_OUT_OF_RANGE": "FCM_START_OUT_OF_RANGE",
    "DATASET_CREDENTIAL_SHAPED_CONTENT": "WORK_TEXT_LOOKS_LIKE_A_KEY",
    "DATASET_EMPTY_AFTER_MISSING_POLICY": "TABLE_TOO_FEW_ROWS",
    **{code: "ALGORITHM_TOO_MUCH_WORK" for code in (
        "DRSA_OPERATION_BUDGET_EXCEEDED", "DRSA_RULE_LIMIT_EXCEEDED", "DEMATEL_OPERATION_BUDGET_EXCEEDED",
        "DEMATEL_ARITHMETIC_BUDGET_EXCEEDED")}}


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    value: str


@dataclass(frozen=True)
class Matrix:
    """A square table: one name for each row and column, in the order of the columns."""

    names: tuple[str, ...]
    values: tuple[tuple[float, ...], ...]


@contextmanager
def refusals() -> Iterator[None]:
    """An algorithm's closed code as one of the codes that the page explains."""
    try:
        yield
    except AlgorithmError as exc:
        code = _REFUSALS.get(exc.code, "ALGORITHM_INPUT_NOT_ACCEPTED")
        raise ToolRefused(code, "" if exc.code in _REFUSALS else exc.code) from None


def cell_number(table: Table, row: int, column: int) -> float:
    cell = table.rows[row][column]
    if not cell:
        raise ToolRefused("TABLE_VALUE_MISSING", table.at(row, column))
    value = table.number(row, column)
    if value is None:
        raise ToolRefused("TABLE_VALUE_NOT_A_NUMBER", table.at(row, column))
    return float(value)


def matrix_of(table: Table, *, low: float, high: float, size: int, places: int = 0) -> Matrix:
    """Names in the first row and the first column; the rows may come in another order than the columns.
    ``places``: the most decimals that the method computes with exactly."""
    names = table.header[1:]
    rows = [row[0] for row in table.rows]
    if len(names) < 2:
        raise ToolRefused("MATRIX_TOO_SMALL")
    if len(names) > size:
        raise ToolRefused("TABLE_TOO_LARGE", str(size))
    if len(set(rows)) != len(rows) or set(rows) != set(names):
        raise ToolRefused("MATRIX_NAMES_DIFFER")
    values = []
    for name in names:
        row = rows.index(name)
        cells = tuple(cell_number(table, row, column) for column in range(1, len(table.header)))
        for column, value in enumerate(cells, start=1):
            if not low <= value <= high:
                raise ToolRefused("TABLE_VALUE_OUT_OF_RANGE", f"{table.at(row, column)} ({low:g} - {high:g})")
            exact = table.number(row, column)
            if places and exact is not None and (exact * 10**places).denominator != 1:
                raise ToolRefused("TABLE_VALUE_TOO_PRECISE", f"{table.at(row, column)} ({table.rows[row][column]})")
        values.append(cells)
    return Matrix(names, tuple(values))


def matrix_dataset(matrix: Matrix) -> Dataset:
    keys = [f"c{number}" for number in range(1, len(matrix.names) + 1)]
    return dataset({"columns": [{"name": key, "type": "NUMERIC"} for key in keys], "object_ids": keys,
                    "rows": matrix.values})


def dataset(document: Mapping[str, Any]) -> Dataset:
    return validated(Dataset, {"schema": DATASET_SCHEMA, **document}, "DATASET_SCHEMA_INVALID")


def shown(value: float) -> str:
    text = f"{value:.{SHOWN}f}"
    return text.removeprefix("-") if not float(text) else text


def record(spec: AlgorithmSpec, table: Table, data: Dataset, *, parameters: Mapping[str, Any], result: Mapping[str, Any],
           checks: Sequence[Check], limits: Sequence[str], reference: str) -> bytes:
    """The full result. ``dataset_sha256`` is of the numbers the calculation used."""
    return json_file({
        "schema": RESULT_SCHEMA, "method": spec.algorithm_id, "method_version": spec.algorithm_version,
        "reference": reference, "input": dict(table.source), "dataset_sha256": dataset_hash(data),
        "number_rule": number_rule(table.marks, "en"),
        "parameters": dict(parameters), "result": dict(result), "limits": list(limits),
        "checks": [{"name": item.name, "passed": item.passed, "value": item.value} for item in checks]})


def report(title: str, spec: AlgorithmSpec, table: Table, data: Dataset, language: str, *, method: str, reference: str,
           parameters: Iterable[tuple[str, object]], body: Sequence[str], checks: Sequence[Check],
           limits: Sequence[str]) -> bytes:
    zh = language == "zh"
    yes, no = ("通過", "未通過") if zh else ("passed", "failed")
    lines = [
        f"# {plain(title)}", "", method, "", f"## {'結果' if zh else 'Result'}", "", *body,
        f"## {'檢查' if zh else 'Checks'}", "",
        *markdown_table(("檢查", "結果", "數值") if zh else ("Check", "Result", "Value"),
                        [(item.name, yes if item.passed else no, item.value) for item in checks]),
        f"## {'限制' if zh else 'Limits'}", "", *(f"- {item}" for item in limits), "",
        f"## {'方法與輸入' if zh else 'Method and input'}", "",
        *markdown_table(("項目", "內容") if zh else ("Item", "Value"),
                        [("方法" if zh else "Method", f"{spec.algorithm_id}, v{spec.algorithm_version}"), *parameters]),
        f"- {'文獻' if zh else 'Reference'}: {reference}",
        f"- {'數字的讀法' if zh else 'How numbers are read'}: {number_rule(table.marks, language)}",
        f"- {'輸入' if zh else 'Input'}: {source_line(table.source, language)}",
        *(f"- {note}" for note in input_notes(table.source, language)),
        f"- {'計算所用數值的 SHA-256' if zh else 'SHA-256 of the values used'}: `{dataset_hash(data)}`", ""]
    return "\n".join(lines).encode("utf-8")
