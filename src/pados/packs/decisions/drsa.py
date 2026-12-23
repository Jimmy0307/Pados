# SPDX-License-Identifier: AGPL-3.0-only
"""DRSA for the web: examples with a known class to approximations and certain "if ... then ..." rules."""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pados.packs.algorithms.contracts import MAX_LABEL, Dataset
from pados.packs.algorithms.drsa import MAX_CLASSES, MAX_CRITERIA, MAX_OBJECTS
from pados.packs.decisions.report import Check, dataset, record, refusals, report
from pados.packs.algorithms.registry import DRSA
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
from pados.work_kinds.writing import LANGUAGE, csv_file, markdown_table, plain

_REFERENCE = ("Greco, Matarazzo & Slowinski, EJOR 129 (2001); Greco, Matarazzo, Slowinski & Stefanowski, RSCTC 2000 "
              "(DOMLEM)")
_ROWS_MIN, _LISTED = 2, 30
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")  # what the method refuses in a word
_BETWEEN = re.compile(r"[,，、;；\n]")
_TEXT: Mapping[str, Mapping[str, Any]] = {
    "zh": {
        "method": "優勢關係粗糙集（DRSA）從已知類別的案例歸納規則。若一個案例在每個準則上都不比另一個差，它的類別也不應該較差；"
                  "違反這一點的案例互相矛盾，不會用來產生確定規則。",
        "quality": "{objects} 個案例中，{good} 個彼此一致；近似品質 {quality}。", "conflict": "互相矛盾的案例",
        "rules": "規則", "rule": ("規則", "符合的案例數", "案例"), "if": "若", "then": "則", "and": " 且 ",
        "AT_LEAST": "{d} 至少為「{c}」", "AT_MOST": "{d} 至多為「{c}」", "no_rules": "資料中沒有確定規則。",
        "approx": "各類別的近似", "approx_head": ("類別範圍", "案例數", "確定屬於", "可能屬於", "邊界", "準確度"),
        "facts": ("決策欄", "類別（由差到好）", "準則", "未使用的欄", "沒有案例的類別（未參與計算）", "因缺值略過的案例"), "none": "無", "row": "列",
        "gain": "越高越好", "cost": "越低越好", "equal": "只比較是否相同", "more": "…（另 {n} 個）",
        "checks": ("每條規則都符合表格中的所有案例", "下近似都包含於上近似"),
        "limits": ("規則描述您提供的案例，不保證適用於新的案例。", "案例很少時，規則可能只是巧合。請看每條規則符合的案例數。",
                   "結果取決於您選擇的準則方向與類別順序。")},
    "en": {
        "method": "The dominance-based rough set approach (DRSA) learns rules from cases with a known class. A case that is at "
                  "least as good as another on every criterion should not be in a worse class; cases that break this "
                  "contradict each other and give no certain rule.",
        "quality": "{good} of {objects} cases are consistent; quality of approximation {quality}.",
        "conflict": "Cases that contradict each other", "rules": "Rules", "rule": ("Rule", "Cases that fit", "Cases"),
        "if": "If", "then": "then", "and": " and ", "AT_LEAST": "{d} is at least \"{c}\"", "AT_MOST": "{d} is at most \"{c}\"",
        "no_rules": "The data gives no certain rule.", "approx": "Approximation of the classes",
        "approx_head": ("Classes", "Cases", "Certainly", "Possibly", "Boundary", "Accuracy"),
        "facts": ("Decision column", "Classes (worst to best)", "Criteria", "Columns not used",
                  "Classes without a case (not used)", "Cases left out (empty cells)"),
        "none": "none", "row": "row", "gain": "higher is better", "cost": "lower is better", "equal": "compared for equality only",
        "more": "… ({n} more)", "checks": ("Every rule holds for every case in the table", "Lower approximations are inside the "
                                           "upper ones"),
        "limits": ("The rules describe the cases you gave. They may not hold for new cases.", "With few cases a rule can be "
                   "chance. Look at how many cases fit it.", "The result depends on the directions and the order of classes "
                   "that you chose.")}}
_DIRECTION = {"GAIN": "gain", "COST": "cost", "NONE": "equal"}


@dataclass(frozen=True)
class Plan:
    """What the person chose, matched with the columns of the table."""

    decision: int
    classes: tuple[str, ...]
    criteria: tuple[tuple[int, str, tuple[str, ...]], ...]  # column, direction, order of words from low to high
    drop: bool


def _list(text: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in _BETWEEN.split(text) if item.strip())


def _choices(values: Mapping[str, Any]) -> tuple[tuple[str, ...], list[tuple[str, str, tuple[str, ...]]]]:
    classes = _list(str(values["classes"]))
    if not 2 <= len(classes) <= MAX_CLASSES or len(set(classes)) != len(classes):
        raise ToolRefused("DRSA_CLASSES_INVALID")
    rows = [(row["column"], row["direction"], _list(row.get("order") or "")) for row in values["criteria"]]
    names = [name for name, _, _ in rows]
    for name, _, order in rows:
        if names.count(name) > 1 or len(set(order)) != len(order) or name == values["decision"]:
            raise ToolRefused("DRSA_CRITERION_INVALID", name[:80])
    if any(len(word) > MAX_LABEL for word in (*classes, *(word for _, _, order in rows for word in order))):
        raise ToolRefused("TABLE_TEXT_TOO_LONG")
    return classes, rows


def plan_of(table: Table, values: Mapping[str, Any]) -> Plan:
    classes, rows = _choices(values)
    criteria = tuple((table.column(name), direction, order) for name, direction, order in rows)
    if table.positions[0] in {table.positions[index] for index, _, _ in criteria}:
        raise ToolRefused("DRSA_FIRST_COLUMN_IS_THE_NAME")
    return Plan(table.column(str(values["decision"])), classes, criteria, values.get("missing") == "DROP")


def _column(table: Table, key: str, index: int, direction: str, order: tuple[str, ...]) -> dict[str, Any]:
    filled = [number for number, row in enumerate(table.rows) if row[index]]
    cells = [table.rows[number][index] for number in filled]
    words = [] if order else [number for number in filled if table.number(number, index) is None]
    if not order and not words:
        return {"name": key, "type": "NUMERIC", "criterion": direction}
    if not order and direction != "NONE":
        if len(words) == len(cells):
            raise ToolRefused("DRSA_ORDER_MISSING", table.header[index][:80])
        raise ToolRefused("TABLE_VALUE_NOT_A_NUMBER", f"{table.at(words[0], index)} ({table.rows[words[0]][index][:40]})")
    domain = order or tuple(sorted(set(cells)))
    for number in filled:  # the first cell that the method can not take is named
        cell = table.rows[number][index]
        if cell not in domain:
            raise ToolRefused("TABLE_VALUE_NOT_IN_LIST", f"{table.at(number, index)} ({cell[:40]})")
        if len(cell) > MAX_LABEL:
            raise ToolRefused("TABLE_TEXT_TOO_LONG", table.at(number, index))
        if _CONTROL.search(cell):
            raise ToolRefused("TABLE_TEXT_HAS_LINE_BREAK", table.at(number, index))
    if any(len(word) > MAX_LABEL for word in domain):
        raise ToolRefused("TABLE_TEXT_TOO_LONG")
    return {"name": key, "type": "NOMINAL" if direction == "NONE" else "ORDINAL", "criterion": direction,
            "domain": domain}


def _used(plan: Plan) -> list[int]:
    return [*(index for index, _, _ in plan.criteria), plan.decision]


def left_out(table: Table, plan: Plan) -> list[int]:
    """The rows with an empty cell in a column that is used."""
    return [number for number, row in enumerate(table.rows) if any(not row[index] for index in _used(plan))]


def classes_with_cases(table: Table, plan: Plan) -> tuple[str, ...]:
    """A class without a case can give no rule, so the calculation gets only the others and the report names it."""
    out = set(left_out(table, plan))
    found = {row[plan.decision] for number, row in enumerate(table.rows) if number not in out}
    return tuple(name for name in plan.classes if name in found)


def dataset_of(table: Table, plan: Plan) -> Dataset:
    names = [row[0] for row in table.rows]
    if len(names) < _ROWS_MIN:
        raise ToolRefused("TABLE_TOO_FEW_ROWS")
    if len(names) > MAX_OBJECTS or len(plan.criteria) > MAX_CRITERIA:
        raise ToolRefused("TABLE_TOO_LARGE")
    for number, name in enumerate(names):
        if not name:
            raise ToolRefused("TABLE_VALUE_MISSING", table.at(number, 0))
        if name in names[:number]:
            raise ToolRefused("TABLE_NAMES_REPEATED", table.at(number, 0))
    used, missing = _used(plan), left_out(table, plan)
    if missing and not plan.drop:
        raise ToolRefused("TABLE_VALUE_MISSING", table.at(missing[0], next(
            index for index in used if not table.rows[missing[0]][index])))
    columns = [_column(table, f"c{number}", *item) for number, item in enumerate(plan.criteria, start=1)]
    _column(table, "decision", plan.decision, "GAIN", plan.classes)  # a word that is no class is named here
    if len(names) - len(missing) < _ROWS_MIN:
        raise ToolRefused("TABLE_TOO_FEW_ROWS")
    if len(classes := classes_with_cases(table, plan)) < 2:
        raise ToolRefused("DRSA_ONE_CLASS_ONLY", ", ".join(classes)[:80])
    columns.append({"name": "decision", "type": "ORDINAL", "criterion": "GAIN", "domain": classes})
    rows = [[_value(table, number, index, column) for index, column in zip(used, columns, strict=True)]
            for number in range(len(names))]
    if plan.drop:  # a dropped row must not be refused for a class that only it has
        rows = [[None] * len(used) if number in set(missing) else row for number, row in enumerate(rows)]
    with refusals():
        return dataset({"columns": columns, "decision": "decision", "object_ids": [f"o{n}" for n in range(1, len(names) + 1)],
                        "missing": "DROP_OBJECT" if plan.drop else "REJECT", "rows": rows})


def _value(table: Table, row: int, index: int, column: Mapping[str, Any]) -> float | str | None:
    cell = table.rows[row][index]
    if not cell:
        return None
    number = table.number(row, index) if column["type"] == "NUMERIC" else None
    return cell if number is None else float(number)


def _check(values: Mapping[str, Any]) -> None:
    _choices(values)
    table = check_table(values)
    if table is not None:
        dataset_of(table, plan_of(table, values))


def _named(found: Mapping[str, Any], table: Table, plan: Plan) -> dict[str, Any]:
    people = {f"o{number}": row[0] for number, row in enumerate(table.rows, start=1)}
    columns = {f"c{number}": table.header[index] for number, (index, _, _) in enumerate(plan.criteria, start=1)}
    groups = ("members", "lower", "upper", "boundary")
    return {**found, "criteria": list(columns.values()), "decision": table.header[plan.decision],
            "inconsistent_objects": [people[key] for key in found["inconsistent_objects"]],
            "approximations": [{**item, **{group: [people[key] for key in item[group]] for group in groups}}
                               for item in found["approximations"]],
            "rules": [{**rule, "covered_objects": [people[key] for key in rule["covered_objects"]],
                       "conditions": [{**part, "attribute": columns[part["attribute"]]} for part in rule["conditions"]]}
                      for rule in found["rules"]]}


def _holds(row: Mapping[str, Any], part: Mapping[str, Any], domain: Sequence[str]) -> bool:
    cell, value = row[part["attribute"]], part["value"]
    if part["operator"] == "=":
        return bool(cell == value)
    left, right = (domain.index(cell), domain.index(value)) if domain else (cell, value)
    return bool(left >= right if part["operator"] == ">=" else left <= right)


def _checks(found: Mapping[str, Any], data: Dataset, names: Sequence[str]) -> list[Check]:
    """Applies every rule to the table again, without the code that made the rules."""
    keys = [column.name for column in data.columns]
    domains = {column.name: column.domain for column in data.columns}
    rows = [dict(zip(keys, row, strict=True)) for row in data.rows if None not in row]
    order, broken = found["classes"], 0
    for rule in found["rules"]:
        limit = order.index(rule["conclusion"]["decision_class"])
        fits = [order.index(row["decision"]) for row in rows
                if all(_holds(row, part, domains[part["attribute"]]) for part in rule["conditions"])]
        up = rule["conclusion"]["union"] == "AT_LEAST"
        broken += len(fits) != rule["support"] or any(place < limit if up else place > limit for place in fits)
    outside = sum(not set(item["lower"]) <= set(item["upper"]) for item in found["approximations"])
    return [Check(names[0], not broken, f"{len(found['rules']) - broken} / {len(found['rules'])}"),
            Check(names[1], not outside, f"{len(found['approximations']) - outside} / {len(found['approximations'])}")]


def _sentence(rule: Mapping[str, Any], decision: str, text: Mapping[str, Any]) -> str:
    parts = [f"{part['attribute']} {part['operator'].replace('>=', '≥').replace('<=', '≤')} "
             f"{part['value'] if isinstance(part['value'], str) else format(part['value'], '.15g')}"
             for part in rule["conditions"]]
    end = text[rule["conclusion"]["union"]].format(d=decision, c=rule["conclusion"]["decision_class"])
    return f"{text['if']} {text['and'].join(parts)}, {text['then']} {end}"


def _some(names: Sequence[str], text: Mapping[str, Any]) -> str:
    more = text["more"].format(n=len(names) - _LISTED) if len(names) > _LISTED else ""
    return ", ".join(names[:_LISTED]) + more


def _body(result: Mapping[str, Any], text: Mapping[str, Any]) -> list[str]:
    conflicts, decision = result["inconsistent_objects"], result["decision"]
    lines = [text["quality"].format(objects=result["objects"], good=result["objects"] - len(conflicts),
                                    quality=f"{result['quality_of_approximation']:.4f}"), ""]
    if conflicts:
        lines += [f"{text['conflict']}: {plain(_some(conflicts, text), 2000)}", ""]
    lines += [f"### {text['rules']}", ""]
    lines += markdown_table(text["rule"], [(_sentence(rule, decision, text), rule["support"], _some(rule["covered_objects"], text))
                                           for rule in result["rules"]]) if result["rules"] else [text["no_rules"], ""]
    return [*lines, f"### {text['approx']}", "", *markdown_table(text["approx_head"], [
        (text[item["union"]].format(d=decision, c=item["decision_class"]),
         *(len(item[group]) for group in ("members", "lower", "upper", "boundary")), f"{item['accuracy']:.4f}")
        for item in result["approximations"]])]


def _facts(result: Mapping[str, Any], table: Table, plan: Plan, text: Mapping[str, Any]) -> list[tuple[str, object]]:
    criteria = ", ".join(f"{table.header[index]} ({text[_DIRECTION[way]]}{': ' + ' < '.join(order) if order else ''})"
                         for index, way, order in plan.criteria)
    used = {0, plan.decision, *(index for index, _, _ in plan.criteria)}
    unused = ", ".join(name for index, name in enumerate(table.header) if index not in used)
    empty = ", ".join(name for name in plan.classes if name not in classes_with_cases(table, plan))
    out = [f"{table.rows[number][0]} ({text['row']} {table.numbers[number]})" for number in left_out(table, plan)]
    return list(zip(text["facts"], (result["decision"], " < ".join(plan.classes), criteria, unused or text["none"],
                                    empty or text["none"], _some(out, text) or text["none"]), strict=True))


def drsa(given: ToolInput) -> ToolResult:
    language = str(given.values.get("language") or "zh")
    text = _TEXT[language]
    table = read_table(given)
    plan = plan_of(table, given.values)
    data = dataset_of(table, plan)
    with refusals():
        parameters = DRSA.parse_parameters({})
        found, _ = DRSA.run(data, parameters)
    result = _named(found, table, plan)
    checks = _checks(found, data, text["checks"])
    choices = {"decision": result["decision"], "classes": list(plan.classes), "missing": "DROP" if plan.drop else "REJECT",
               "classes_without_cases": [name for name in plan.classes if name not in classes_with_cases(table, plan)],
               "rows_left_out": [{"name": table.rows[number][0], "row": table.numbers[number]} for number in left_out(table, plan)],
               "criteria": [{"column": table.header[index], "direction": way, "order": list(order)}
                            for index, way, order in plan.criteria]}
    rules = [(_sentence(rule, result["decision"], text), rule["support"], rule["strength"], "; ".join(rule["covered_objects"]))
             for rule in result["rules"]]
    files = {
        "report.md": report(given.title, DRSA, table, data, language, method=text["method"], reference=_REFERENCE,
                            parameters=_facts(result, table, plan, text), body=_body(result, text), checks=checks,
                            limits=text["limits"]),
        "result.json": record(DRSA, table, data, parameters={**parameters.model_dump(mode="json"), **choices}, result=result,
                              checks=checks, limits=text["limits"], reference=_REFERENCE),
        "rules.csv": csv_file([("rule", "support", "strength", "cases"), *rules])}
    return ToolResult(Outcome.COMPLETE if all(item.passed for item in checks) else Outcome.UNRESOLVED, files,
                      {"cases": result["objects"], "rows_left_out": result["dropped_objects"], "rules": len(rules),
                       "contradicting_cases": len(result["inconsistent_objects"])})


KIND = WorkKind(
    "DRSA_RULES", "2", Label("從案例歸納決策規則（DRSA）", "Learn decision rules from cases (DRSA)"),
    Label("由已知結果的案例表，找出確定的「若…則…」規則，並指出互相矛盾的案例。第一欄是案例名稱，每列一個案例。",
          "From a table of cases with a known result, finds certain \"if ... then ...\" rules and names the cases that "
          "contradict each other. The first column holds the name of the case; one row for each case."), Runs.TOOL,
    inputs=(*TABLE_INPUTS,
            InputField("decision", FieldKind.TEXT, Label("結果欄的名稱", "Name of the result column"), 100),
            InputField("classes", FieldKind.TEXT, Label("結果的類別，由差到好", "Classes of the result, worst to best"), 500,
                       Label("以逗號分隔，例如：差, 普通, 好", "With commas, for example: bad, medium, good")),
            InputField("criteria", FieldKind.TABLE, Label("準則", "Criteria"), MAX_CRITERIA,
                       Label("每個要使用的欄填一列。儲存格是文字時，請寫出由低到高的順序。沒有列出的欄不會使用，報告會說明。",
                             "One row for each column to use. When its cells are words, write their order from low to high. A "
                             "column that is not listed is not used, and the report says so."),
                       columns=(Column("column", Label("欄位名稱", "Name of the column"), maximum=100),
                                Column("direction", Label("方向", "Direction"), (
                                    Choice("GAIN", Label("越高越好", "Higher is better")),
                                    Choice("COST", Label("越低越好", "Lower is better")),
                                    Choice("NONE", Label("沒有好壞，只比較是否相同", "Neither; compared for equality only")))),
                                Column("order", Label("文字的順序，由低到高（選填）", "Order of the words, low to high (optional)"),
                                       required=False, maximum=300))),
            InputField("missing", FieldKind.CHOICE, Label("有空白儲存格時", "When a cell is empty"), 1, choices=(
                Choice("REJECT", Label("停止並指出位置", "Stop and name the cell")),
                Choice("DROP", Label("略過那一列，並在報告中說明", "Leave the row out, and say so in the report")))), LANGUAGE),
    outputs=(OutputFile("report.md", "text/markdown", Label("規則報告", "Report")),
             OutputFile("rules.csv", "text/csv", Label("規則表", "Table of rules")),
             OutputFile("result.json", "application/json", Label("完整結果", "Full result"))),
    tool=drsa, timeout_seconds=600, check=_check)
