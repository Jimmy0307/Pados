# SPDX-License-Identifier: AGPL-3.0-only
"""A fuzzy cognitive map for the web: weights between concepts and a start state to the state it settles in."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pados.packs.algorithms.fcm import MAX_CONCEPTS
from pados.packs.decisions.report import (
    Check,
    Matrix,
    matrix_dataset,
    matrix_of,
    record,
    refusals,
    report,
    shown,
)
from pados.packs.algorithms.registry import FCM
from pados.work_kinds.contract import (
    Choice,
    Column,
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
from pados.work_kinds.tables import TABLE_INPUTS, Table, check_table, read_table
from pados.work_kinds.cells import number_of
from pados.work_kinds.writing import LANGUAGE, csv_file, markdown_table

_REFERENCE = "Kosko, Int. J. Man-Machine Studies 24 (1986); Stylios & Groumpos (2004); Papageorgiou (2011)"
_DEFAULTS = {"steepness": "1", "max_iterations": "100"}
_SIGNED = {"TANH", "TRIVALENT"}
_TRANSFER = {"SIGMOID": "f(x) = 1 / (1 + e^(−λx))", "TANH": "f(x) = tanh(λx)", "BIVALENT": "f(x) = 1 (x > 0), 0 (x ≤ 0)",
             "TRIVALENT": "f(x) = 1 (x > 0), 0 (x = 0), −1 (x < 0)"}
_TEXT: Mapping[str, Mapping[str, Any]] = {
    "zh": {
        "method": "模糊認知圖從起始狀態開始，依概念之間的權重反覆計算，直到狀態不再改變、開始循環，或達到計算次數上限。",
        "FIXED_POINT": "計算 {n} 次後已收斂：最後一步中每個數值的改變都不超過 {e}；繼續計算檢查後，狀態仍停在同一處（相差不超過 {t}）。",
        "LIMIT_CYCLE": "計算 {n} 次後，狀態每 {p} 步完全重複一次（循環），沒有單一的最終狀態。下表是最後一步。",
        "MAX_ITERATIONS": "計算 {n} 次後仍無法判定：狀態還在改變（也可能只是改變得很慢），可能會收斂、循環或兩者皆非。下表不是最終答案；可提高計算次數上限再試。",
        "head": ("概念", "起始", "結束", "改變", "固定"), "yes": "是", "no": "",
        "facts": ("公式", "轉換函數", "更新規則", "陡峭度 λ", "計算次數上限", "收斂誤差"),
        "formula": {"KOSKO": "A(t+1) = f(Σ A_j(t)·w_ji)，j ≠ i", "MODIFIED_KOSKO": "A(t+1) = f(A_i(t) + Σ A_j(t)·w_ji)，j ≠ i",
                    "RESCALED": "A(t+1) = f((2A_i(t) − 1) + Σ (2A_j(t) − 1)·w_ji)，j ≠ i"}, "with": "其中",
        "checks": ("已收斂或進入循環", "所有數值都在允許範圍內"),
        "limits": ("結果完全取決於您輸入的權重與起始狀態。", "數值只能互相比較，不是機率也不是預測。",
                   "不同的轉換函數、更新規則或陡峭度會得到不同的結果。")},
    "en": {
        "method": "A fuzzy cognitive map starts from the start state and applies the weights between the concepts again and "
                  "again, until the state no longer changes, repeats, or the limit of iterations is reached.",
        "FIXED_POINT": "Converged after {n} iterations: in the last step no value changed by more than {e}, and in further steps, "
                       "computed as a check, the state stayed there (within {t}).",
        "LIMIT_CYCLE": "After {n} iterations the state repeats exactly every {p} steps (a cycle). There is no single final state; the table "
                       "shows the last step.",
        "MAX_ITERATIONS": "Undecided after {n} iterations: the state still changes, if only slowly. It may settle, repeat or do neither. The "
                          "table is not a final answer; a higher limit of iterations may decide it.",
        "head": ("Concept", "Start", "End", "Change", "Fixed"), "yes": "yes", "no": "",
        "facts": ("Formula", "Transfer function", "Update rule", "Steepness λ", "Limit of iterations", "Convergence tolerance"),
        "formula": {"KOSKO": "A(t+1) = f(Σ A_j(t)·w_ji), j ≠ i", "MODIFIED_KOSKO": "A(t+1) = f(A_i(t) + Σ A_j(t)·w_ji), j ≠ i",
                    "RESCALED": "A(t+1) = f((2A_i(t) − 1) + Σ (2A_j(t) − 1)·w_ji), j ≠ i"}, "with": "with",
        "checks": ("Converged, or repeats", "Every value is in the allowed range"),
        "limits": ("The result rests on the weights and the start state you entered.", "Values can be compared with each "
                   "other. They are neither probabilities nor forecasts.", "Another transfer function, update rule or "
                   "steepness gives another result.")}}


def _matrix(table: Table) -> Matrix:
    matrix = matrix_of(table, low=-1.0, high=1.0, size=MAX_CONCEPTS)
    for index, row in enumerate(matrix.values):
        if row[index]:
            raise ToolRefused("MATRIX_DIAGONAL_NOT_ZERO", matrix.names[index][:80])
    return matrix


def _start(values: Mapping[str, Any]) -> dict[str, tuple[float, bool]]:
    if values.get("update_rule") == "RESCALED" and values.get("transfer") in _SIGNED:
        raise ToolRefused("FCM_RULE_NEEDS_0_TO_1")  # 2A - 1 maps 0..1 to -1..1; from -1..1 it would leave the range
    if not float(values.get("steepness") or 1):
        raise ToolRefused("WORK_NUMBER_INVALID", "steepness (> 0)")
    if not float(values.get("max_iterations") or 1).is_integer():
        raise ToolRefused("WORK_NUMBER_INVALID", "max_iterations")
    low = -1 if values.get("transfer") in _SIGNED else 0
    found: dict[str, tuple[float, bool]] = {}
    for row in values.get("start") or ():
        value = number_of(row["value"])
        name = " ".join(row["concept"].split())
        if name in found:
            raise ToolRefused("TABLE_NAMES_REPEATED", name[:80])
        if value is None:
            raise ToolRefused("TABLE_VALUE_NOT_A_NUMBER", name[:80])
        if not low <= value <= 1:
            raise ToolRefused("FCM_START_OUT_OF_RANGE", f"{name[:80]} ({low} - 1)")
        if value * 10**9 % 1:  # the calculation rounds to ten decimals; a smaller start would silently become 0
            raise ToolRefused("TABLE_VALUE_TOO_PRECISE", name[:80])
        found[name] = (float(value), row["fixed"] == "YES")
    return found


def _match(matrix: Matrix, start: Mapping[str, tuple[float, bool]]) -> list[tuple[float, bool]]:
    known = {" ".join(name.split()): name for name in matrix.names}
    if other := next((name for name in start if name not in known), None):
        raise ToolRefused("FCM_START_UNKNOWN", other[:80])
    if missing := next((name for name in known if name not in start), None):
        raise ToolRefused("FCM_START_MISSING", missing[:80])
    return [start[name] for name in known]


def _check(values: Mapping[str, Any]) -> None:
    start = _start(values)
    table = check_table(values, corner=True)
    if table is not None:
        _match(_matrix(table), start)


def _parameters(values: Mapping[str, Any], start: Sequence[tuple[float, bool]]) -> dict[str, Any]:
    given = {**_DEFAULTS, **{key: values[key] for key in _DEFAULTS if values.get(key)}}
    return {"initial_state": {f"c{number}": value for number, (value, _) in enumerate(start, start=1)},
            "clamped": [f"c{number}" for number, (_, fixed) in enumerate(start, start=1) if fixed],
            "transfer": values["transfer"], "update_rule": values["update_rule"],
            "steepness": float(given["steepness"]), "max_iterations": int(float(given["max_iterations"]))}


def _named(found: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    return {**found, "concepts": list(names), "final_state": dict(zip(names, found["final_state"].values(), strict=True))}


def _checks(result: Mapping[str, Any], transfer: str, names: Sequence[str]) -> list[Check]:
    low = -1.0 if transfer in _SIGNED else 0.0
    values = [value for state in result["trajectory"] for value in state]
    return [Check(names[0], result["status"] != "MAX_ITERATIONS", result["status"]),
            Check(names[1], all(low <= value <= 1.0 for value in values), f"{min(values):.4f} - {max(values):.4f}")]


def fcm(given: ToolInput) -> ToolResult:
    language = str(given.values.get("language") or "zh")
    text = _TEXT[language]
    table = read_table(given, corner=True)
    matrix = _matrix(table)
    start = _match(matrix, _start(given.values))
    raw = _parameters(given.values, start)
    with refusals():
        data = matrix_dataset(matrix)
        parameters = FCM.parse_parameters(raw)
        found, _ = FCM.run(data, parameters)
    result = _named(found, matrix.names)
    checks = _checks(result, raw["transfer"], text["checks"])
    rows = [(name, shown(value), shown(end), shown(end - value), text["yes"] if fixed else text["no"])
            for (value, fixed), (name, end) in zip(start, result["final_state"].items(), strict=True)]
    used = parameters.model_dump(mode="json")
    words = text[result["status"]].format(n=result["iterations"], p=result["period"], e=f"{used['epsilon']:g}", t=f"{10 * used['epsilon']:g}")
    facts = list(zip(text["facts"], (
        f"{text['formula'][used['update_rule']]}; {text['with']} {_TRANSFER[used['transfer']]}", used["transfer"], used["update_rule"], used["steepness"], used["max_iterations"],
                                     used["epsilon"]), strict=True))
    clean = {**used, "initial_state": dict(zip(matrix.names, (value for value, _ in start), strict=True)),
             "clamped": [name for name, (_, fixed) in zip(matrix.names, start, strict=True) if fixed]}
    files = {
        "report.md": report(given.title, FCM, table, data, language, method=text["method"], reference=_REFERENCE,
                            parameters=facts, body=[words, "", *markdown_table(text["head"], rows)], checks=checks,
                            limits=text["limits"]),
        "result.json": record(FCM, table, data, parameters=clean, result=result, checks=checks, limits=text["limits"],
                              reference=_REFERENCE),
        "states.csv": csv_file([("step", *matrix.names), *((step, *state) for step, state in enumerate(result["trajectory"]))])}
    done = all(item.passed for item in checks)
    return ToolResult(Outcome.COMPLETE if done else Outcome.PARTIAL, files,
                      {"concepts": len(matrix.names), "status": result["status"], "iterations": result["iterations"]})


def _choices(*items: tuple[str, str, str]) -> tuple[Choice, ...]:
    return tuple(Choice(value, Label(zh, en)) for value, zh, en in items)


KIND = WorkKind(
    "FCM_SIMULATION", "3", Label("模糊認知圖模擬", "Fuzzy cognitive map"),
    Label("由概念之間的影響權重（-1 到 1）與起始狀態，計算整個系統最後會停在哪裡。第一列與第一欄都是概念名稱，對角線填 0；列影響欄。",
          "From weights between concepts (-1 to 1) and a start state, computes where the whole system settles. The first row "
          "and the first column hold the concepts; the diagonal is 0; a row influences a column."), Runs.TOOL,
    inputs=(*TABLE_INPUTS,
            InputField("start", FieldKind.TABLE, Label("起始狀態", "Start state"), MAX_CONCEPTS,
                       Label("每個概念填一列。S 形與二值函數為 0 到 1，其他為 -1 到 1。「固定」的概念在計算中不會改變。",
                             "One row for each concept. From 0 to 1 for the S-curve and the two-valued function, from -1 to 1 "
                             "for the others. A fixed concept does not change."),
                       columns=(Column("concept", Label("概念", "Concept"), maximum=100),
                                Column("value", Label("起始值", "Start value"), maximum=20),
                                Column("fixed", Label("固定", "Fixed"), _choices(("NO", "否", "No"), ("YES", "是", "Yes"))))),
            InputField("transfer", FieldKind.CHOICE, Label("轉換函數", "Transfer function"), 1, choices=_choices(
                ("SIGMOID", "S 形函數（0 到 1）", "S-curve (0 to 1)"), ("TANH", "雙曲正切（-1 到 1）", "Hyperbolic tangent (-1 to 1)"),
                ("BIVALENT", "二值（0 或 1）", "Two values (0 or 1)"),
                ("TRIVALENT", "三值（-1、0、1）", "Three values (-1, 0, 1)"))),
            InputField("update_rule", FieldKind.CHOICE, Label("更新規則", "Update rule"), 1, choices=_choices(
                ("KOSKO", "Kosko：只看其他概念", "Kosko: the other concepts only"),
                ("MODIFIED_KOSKO", "修正 Kosko：加上概念原本的值", "Modified Kosko: adds the concept's own value"),
                ("RESCALED", "重新尺度化（只適用 0 到 1 的函數）", "Rescaled (only with a function from 0 to 1)"))),
            InputField("steepness", FieldKind.NUMBER, Label("陡峭度", "Steepness"), 100,
                       Label("選填，大於 0；留空為 1。", "Optional, above 0. Empty: 1."), required=False),
            InputField("max_iterations", FieldKind.NUMBER, Label("計算次數上限", "Limit of iterations"), 500,
                       Label("選填；留空為 100。", "Optional. Empty: 100."), required=False, minimum=1), LANGUAGE),
    outputs=(OutputFile("report.md", "text/markdown", Label("模擬報告", "Report")),
             OutputFile("states.csv", "text/csv", Label("每一步的狀態", "State at every step")),
             OutputFile("result.json", "application/json", Label("完整結果", "Full result"))),
    tool=fcm, timeout_seconds=300, check=_check)
