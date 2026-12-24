# SPDX-License-Identifier: AGPL-3.0-only
"""DEMATEL for the web: a matrix of direct influence to causes, effects and the strongest relations."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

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
from pados.packs.algorithms.mcdm import DECIMAL_PLACES, MAX_DIRECT_VALUE, MAX_FACTORS
from pados.packs.algorithms.registry import DEMATEL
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
from pados.work_kinds.tables import TABLE_INPUTS, Table, check_table, read_table
from pados.work_kinds.writing import LANGUAGE, csv_file, markdown_table

_REFERENCE = "Gabus & Fontela (1972, 1973); Tzeng, Chiang & Li, Expert Systems with Applications 32 (2007)"
_TOLERANCE = 1e-6
_TEXT: Mapping[str, Mapping[str, Any]] = {
    "zh": {
        "method": "DEMATEL 由「誰直接影響誰」的評分，算出包含間接影響的總影響關係。中心度 (D+R) 表示因素的重要程度；"
                  "原因度 (D-R) 為正的是原因，為負的是結果。",
        "scores": ("因素", "影響他人 D", "受影響 R", "中心度 D+R", "原因度 D-R", "類別"),
        "groups": {"CAUSE": "原因", "EFFECT": "結果", "NEUTRAL": "中性"}, "total": "總影響矩陣 T（列影響欄）",
        "edges": "高於門檻的影響", "edge": ("由", "影響", "強度"), "no_edges": "沒有任何影響高於門檻。",
        "threshold": "門檻", "mean": "T 的平均值", "chosen": "自行指定", "scale": "正規化除數 s（各列總和與各欄總和中最大的一個，N = A / s）",
        "checks": ("T = N + N×T 的最大相對誤差", "D 總和等於 R 總和（相對誤差）"),
        "limits": ("結果完全取決於您輸入的評分；PADOS 不判斷評分是否正確。", "只處理一個矩陣。多位專家的評分請先自行平均。",
                   "門檻會改變列出的影響，但不會改變 D、R 或類別。", "這是影響關係的分析，不是因果關係的證明。")},
    "en": {
        "method": "DEMATEL turns scores of who directly influences whom into total influence, with the indirect influence. "
                  "Prominence (D+R) tells how much a factor matters; a factor with a positive relation (D-R) is a cause, "
                  "one with a negative relation is an effect.",
        "scores": ("Factor", "Gives D", "Receives R", "Prominence D+R", "Relation D-R", "Group"),
        "groups": {"CAUSE": "cause", "EFFECT": "effect", "NEUTRAL": "neutral"},
        "total": "Total relation matrix T (a row influences a column)", "edges": "Influences above the threshold",
        "edge": ("From", "To", "Strength"), "no_edges": "No influence is above the threshold.", "threshold": "Threshold",
        "mean": "mean of T", "chosen": "chosen", "scale": "Divisor s of the normalization (the largest of all row sums and column sums, N = A / s)",
        "checks": ("Largest relative error of T = N + N×T", "Sum of D equals sum of R (relative error)"),
        "limits": ("The result rests on the scores you entered; PADOS does not judge them.", "One matrix only. Average the "
                   "scores of several experts first.", "The threshold changes the listed influences, not D, R or the group.",
                   "This analyses judged influence. It does not prove cause and effect.")}}


def _matrix(table: Table) -> Matrix:
    matrix = matrix_of(table, low=0.0, high=MAX_DIRECT_VALUE, size=MAX_FACTORS, places=DECIMAL_PLACES)
    for index, row in enumerate(matrix.values):
        if row[index]:
            raise ToolRefused("MATRIX_DIAGONAL_NOT_ZERO", matrix.names[index][:80])
    return matrix


def _check(values: Mapping[str, Any]) -> None:
    table = check_table(values, corner=True)
    if table is not None:
        _matrix(table)


def _checks(result: Mapping[str, Any], names: Sequence[str]) -> list[Check]:
    normal, total = result["normalized"], result["total_relation"]
    size = range(len(total))
    # The reported values are rounded, and near a matrix without a solution they are very large: compare with their size.
    scale = max(1.0, *(abs(value) for row in total for value in row))
    error = max(abs(total[i][j] - normal[i][j] - sum(normal[i][k] * total[k][j] for k in size)) for i in size for j in size) / scale
    gap = abs(sum(item["dispatch"] for item in result["scores"]) - sum(item["receive"] for item in result["scores"])) / (scale * len(total))
    return [Check(names[0], error <= _TOLERANCE, f"{error:.1e}"), Check(names[1], gap <= _TOLERANCE, f"{gap:.1e}")]


def _named(result: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    real = {f"c{number}": name for number, name in enumerate(names, start=1)}
    return {**result, "factors": list(names),
            "scores": [{**item, "factor": real[item["factor"]]} for item in result["scores"]],
            "edges": [{**item, "source": real[item["source"]], "target": real[item["target"]]} for item in result["edges"]]}


def _score_rows(result: Mapping[str, Any], text: Mapping[str, Any]) -> list[tuple[object, ...]]:
    ranked = sorted(result["scores"], key=lambda item: -item["prominence"])
    return [(item["factor"], *(shown(item[key]) for key in ("dispatch", "receive", "prominence", "relation")),
             text["groups"][item["group"]]) for item in ranked]


def _body(result: Mapping[str, Any], text: Mapping[str, Any]) -> list[str]:
    edges = sorted(result["edges"], key=lambda item: -item["weight"])
    names = result["factors"]
    return [*markdown_table(text["scores"], _score_rows(result, text)), f"### {text['edges']} ({shown(result['threshold'])})", "",
            *(markdown_table(text["edge"], [(item["source"], item["target"], shown(item["weight"])) for item in edges])
              if edges else [text["no_edges"], ""]),
            f"### {text['total']}", "",
            *markdown_table(("", *names), [(name, *map(shown, row))
                                           for name, row in zip(names, result["total_relation"], strict=True)])]


def dematel(given: ToolInput) -> ToolResult:
    language = str(given.values.get("language") or "zh")
    text = _TEXT[language]
    table = read_table(given, corner=True)
    matrix = _matrix(table)
    chosen = str(given.values.get("threshold") or "")
    raw = {"threshold_mode": "VALUE", "threshold_value": float(chosen)} if chosen else {}
    with refusals():
        data = matrix_dataset(matrix)
        parameters = DEMATEL.parse_parameters(raw)
        found, _ = DEMATEL.run(data, parameters)
    result = _named(found, matrix.names)
    checks = _checks(result, text["checks"])
    mode = text["chosen"] if chosen else text["mean"]
    facts = [(text["threshold"], f"{result['threshold']} ({mode})"), (text["scale"], result["normalization"])]
    limits = text["limits"]
    names = matrix.names
    files = {
        "report.md": report(given.title, DEMATEL, table, data, language, method=text["method"], reference=_REFERENCE,
                            parameters=facts, body=_body(result, text), checks=checks, limits=limits),
        "result.json": record(DEMATEL, table, data, parameters=parameters.model_dump(mode="json"), result=result,
                              checks=checks, limits=limits, reference=_REFERENCE),
        "factors.csv": csv_file([text["scores"], *((item["factor"], item["dispatch"], item["receive"], item["prominence"],
                                                    item["relation"], text["groups"][item["group"]])
                                                   for item in result["scores"])]),
        "total-relation.csv": csv_file([("", *names), *((name, *row) for name, row in zip(
            names, result["total_relation"], strict=True))])}
    return ToolResult(Outcome.COMPLETE if all(item.passed for item in checks) else Outcome.UNRESOLVED, files,
                      {"factors": len(names), "influences": len(result["edges"]),
                       "checks_failed": sum(not item.passed for item in checks)})


KIND = WorkKind(
    "DEMATEL_ANALYSIS", "3", Label("DEMATEL 因素影響分析", "DEMATEL analysis of influence"),
    Label("由「誰影響誰」的評分表，找出哪些因素是原因、哪些是結果，以及最強的影響。第一列與第一欄都是因素名稱，對角線填 0。",
          "From a table of who influences whom, finds which factors are causes, which are effects, and the strongest "
          "influences. The first row and the first column hold the factors; the diagonal is 0."), Runs.TOOL,
    inputs=(*TABLE_INPUTS,
            InputField("threshold", FieldKind.NUMBER, Label("門檻", "Threshold"), 1_000_000,
                       Label("選填。只列出強度高於此值的影響；留空則使用平均值。",
                             "Optional. Only influences above it are listed. Empty: the mean."), required=False), LANGUAGE),
    outputs=(OutputFile("report.md", "text/markdown", Label("分析報告", "Report")),
             OutputFile("factors.csv", "text/csv", Label("因素表", "Table of factors")),
             OutputFile("total-relation.csv", "text/csv", Label("總影響矩陣", "Total relation matrix")),
             OutputFile("result.json", "application/json", Label("完整結果", "Full result"))),
    tool=dematel, timeout_seconds=300, check=_check)
