# SPDX-License-Identifier: AGPL-3.0-only
"""The decision kinds against published or hand-computed examples, and what they say about unfit tables."""
from __future__ import annotations

import csv
import io
import json
import math
from typing import Any

import pytest

from pados.packs.decisions import drsa as kind_drsa
from pados.packs.algorithms.contracts import AlgorithmError
from pados.packs.decisions.report import refusals, shown
from pados.work_kinds import inputs, registry
from pados.work_kinds.contract import Document, Outcome, ToolInput, ToolRefused, ToolResult
from pados.work_kinds.inputs import InputRefused
from tests.work_kinds.test_work_kinds import document, given, kind

# Two factors by hand: A = [[0, 2], [1, 0]], s = 2, N = [[0, 1], [.5, 0]], T = N (I - N)^-1 = [[1, 2], [1, 1]].
TWO = "\tPrice\t品質\nPrice\t0\t2\n品質\t1\t0"
# Students example of Slowinski, Greco & Matarazzo (Search Methodologies, 2005); hand computation in test_algo_drsa.py.
STUDENTS = """Student,Mathematics,Physics,Literature,Overall
S1,good,medium,bad,bad
S2,medium,medium,bad,medium
S3,medium,medium,medium,medium
S4,good,good,medium,good
S5,good,medium,good,good
S6,good,good,good,good
S7,bad,bad,bad,bad
S8,bad,bad,medium,bad"""
ORDER = "bad, medium, good"
DRSA: dict[str, Any] = {"decision": "Overall", "classes": ORDER, "missing": "REJECT", "language": "en", "criteria": [
    {"column": name, "direction": "GAIN", "order": ORDER} for name in ("Mathematics", "Physics", "Literature")]}
FCM: dict[str, Any] = {"transfer": "SIGMOID", "update_rule": "KOSKO", "language": "en"}


def run(name: str, *documents: Document, **values: Any) -> ToolResult:
    """Through the same check of typed values as a real request."""
    typed = inputs.clean(kind(name), values) if not documents else values
    tool = kind(name).tool
    assert tool is not None
    return tool(given("document", *documents, **typed))


def result(found: ToolResult) -> dict[str, Any]:
    return dict(json.loads(found.files["result.json"]))


def rows(found: ToolResult, name: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(found.files[name].decode("utf-8-sig"))))


def refused(name: str, **values: Any) -> str:
    with pytest.raises(InputRefused) as caught:
        inputs.clean(kind(name), values)
    return str(caught.value)


def start(**values: str) -> list[dict[str, str]]:
    return [{"concept": name, "value": value.strip("!"), "fixed": "YES" if "!" in value else "NO"}
            for name, value in values.items()]


# --- DEMATEL ----------------------------------------------------------------------------------------------------------
def test_dematel_equals_the_hand_computation_and_keeps_the_names() -> None:
    found = run("DEMATEL_ANALYSIS", table=TWO, language="zh")
    data = result(found)["result"]
    assert found.outcome is Outcome.COMPLETE and data["total_relation"] == [[1.0, 2.0], [1.0, 1.0]]
    assert [(item["factor"], item["prominence"], item["relation"], item["group"]) for item in data["scores"]] == [
        ("Price", 5.0, 1.0, "CAUSE"), ("品質", 5.0, -1.0, "EFFECT")]
    assert data["threshold"] == 1.25 and data["edges"] == [{"source": "Price", "target": "品質", "weight": 2.0}]
    assert rows(found, "total-relation.csv") == [["", "Price", "品質"], ["Price", "1.0", "2.0"], ["品質", "1.0", "1.0"]]
    text = found.files["report.md"].decode()
    assert "| 品質 | 2.0000 | 3.0000 | 5.0000 | -1.0000 | 結果 |" in text and "未通過" not in text
    assert result(found)["input"]["sha256"] in text and result(found)["dataset_sha256"] in text


def test_dematel_three_factors_against_an_independent_series() -> None:
    """T is also the sum N + N^2 + N^3 + ..., which does not use the inverse."""
    direct = [[0, 3, 2], [1, 0, 3], [2, 1, 0]]
    table = "\n".join(["x,a,b,c", *(f"{name},{','.join(map(str, row))}" for name, row in zip("abc", direct, strict=True))])
    scale = max(*(sum(row) for row in direct), *(sum(column) for column in zip(*direct, strict=True)))
    normal = [[value / scale for value in row] for row in direct]
    power, total = normal, normal
    for _ in range(400):
        power = [[sum(power[i][k] * normal[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
        total = [[total[i][j] + power[i][j] for j in range(3)] for i in range(3)]
    data = result(run("DEMATEL_ANALYSIS", table=table, threshold="0.5", language="en"))
    assert all(math.isclose(data["result"]["total_relation"][i][j], total[i][j], abs_tol=1e-8) for i in range(3) for j in range(3))
    assert data["result"]["threshold"] == 0.5 and data["parameters"]["threshold_mode"] == "VALUE"


def test_an_imported_matrix_gives_the_same_numbers_as_a_typed_one() -> None:
    source = document("m.csv", "x,Price,品質\n品質,1,0\nPrice,0,2\n")  # rows in another order
    found = run("DEMATEL_ANALYSIS", source, language="en")
    typed = run("DEMATEL_ANALYSIS", table=TWO, language="en")
    assert result(found)["result"] == result(typed)["result"]
    assert result(found)["dataset_sha256"] == result(typed)["dataset_sha256"]
    assert source.sha256 in found.files["report.md"].decode()


def test_a_corner_that_the_import_left_empty_is_read() -> None:
    found = run("DEMATEL_ANALYSIS", document("m.csv", ",Price,品質\nPrice,0,2\n品質,1,0\n"), language="en")
    assert result(found)["result"]["total_relation"] == [[1.0, 2.0], [1.0, 1.0]]


@pytest.mark.parametrize(("table", "message"), [
    ("x,a,b\na,0,\nb,1,0", "TABLE_VALUE_MISSING: C2"),
    ("x,a,b\na,0,high\nb,1,0", "TABLE_VALUE_NOT_A_NUMBER: C2"),
    ("x,a,b\na,0,-1\nb,1,0", "TABLE_VALUE_OUT_OF_RANGE: C2"),
    ("x,a,b\na,0,1\nc,1,0", "MATRIX_NAMES_DIFFER"),
    ("x,a,b\na,0,1", "MATRIX_NAMES_DIFFER"),
    ("x,a\na,0", "MATRIX_TOO_SMALL"),
    ("x,a,b\na,2,1\nb,1,0", "MATRIX_DIAGONAL_NOT_ZERO: a"),
    ("x,a,b", "TABLE_TOO_FEW_ROWS"),
    ("x,a,a\na,0,1\na,1,0", "TABLE_HEADER_REPEATED: C1"),
    ("x,a,b\na,0,1,5,6\nb,1,0", "TABLE_ROW_LENGTH: 2"),
    ('x,a,b\na,"0,1\nb,1,0', "TABLE_NOT_READABLE"),
])
def test_an_unfit_matrix_is_named_before_anyone_approves(table: str, message: str) -> None:
    assert refused("DEMATEL_ANALYSIS", table=table, language="en").startswith(message)


def test_a_table_is_given_once_and_numbers_are_numbers() -> None:
    chosen = [{"document_id": "a", "version": 1}]
    assert refused("DEMATEL_ANALYSIS", language="en") == "TABLE_MISSING"
    assert refused("DEMATEL_ANALYSIS", language="en", table=TWO, document=chosen) == "TABLE_GIVEN_TWICE"
    for value in ("-1", "x", "1e3", "NaN", "1000001"):
        assert refused("DEMATEL_ANALYSIS", language="en", table=TWO, threshold=value).startswith("WORK_NUMBER_INVALID: threshold")


@pytest.mark.parametrize(("table", "code"), [("x,a,b\na,0,0\nb,0,0", "MATRIX_ALL_ZERO"), ("x,a,b\na,0,1\nb,1,0",
                          "DEMATEL_HAS_NO_SOLUTION")])
def test_a_matrix_without_an_answer_says_so(table: str, code: str) -> None:
    with pytest.raises(ToolRefused, match=code):
        run("DEMATEL_ANALYSIS", table=table, language="en")


def test_a_value_with_too_many_decimals_is_named_before_anything_is_stored() -> None:
    assert refused("DEMATEL_ANALYSIS", table="x,a,b\na,0,0.1234567891\nb,1,0", language="en") == (
        "TABLE_VALUE_TOO_PRECISE: C2 (0.1234567891)")


# --- DRSA -------------------------------------------------------------------------------------------------------------
def test_drsa_equals_the_published_students_example() -> None:
    found = run("DRSA_RULES", table=STUDENTS, **DRSA)
    data = result(found)
    assert found.outcome is Outcome.COMPLETE and data["result"]["quality_of_approximation"] == 0.75
    assert data["result"]["inconsistent_objects"] == ["S1", "S2"] and all(item["passed"] for item in data["checks"])
    assert [(row[0], row[1], row[3]) for row in rows(found, "rules.csv")[1:]] == [
        ('If Physics ≥ good, then Overall is at least "good"', "2", "S4; S6"),
        ('If Literature ≥ good, then Overall is at least "good"', "2", "S5; S6"),
        ('If Mathematics ≥ medium and Literature ≥ medium, then Overall is at least "medium"', "4", "S3; S4; S5; S6"),
        ('If Mathematics ≤ bad, then Overall is at most "bad"', "2", "S7; S8"),
        ('If Mathematics ≤ medium, then Overall is at most "medium"', "4", "S2; S3; S7; S8"),
        ('If Literature ≤ bad, then Overall is at most "medium"', "3", "S1; S2; S7")]
    assert "S1, S2" in found.files["report.md"].decode()


def test_drsa_says_what_it_left_out() -> None:
    table = "Name,Cost,Colour,Note,Class\na,10,red,x,ok\nb,20,blue,y,no\nc,,red,z,ok"
    chosen = {"decision": "Class", "classes": "no、ok", "language": "zh", "criteria": [
        {"column": "Cost", "direction": "COST"}, {"column": "Colour", "direction": "NONE"}]}
    assert refused("DRSA_RULES", table=table, missing="REJECT", **chosen) == "TABLE_VALUE_MISSING: B4"
    found = run("DRSA_RULES", table=table, missing="DROP", **chosen)
    assert result(found)["result"]["dropped_objects"] == 1 and found.evidence["rows_left_out"] == 1
    text = found.files["report.md"].decode()
    assert "| 未使用的欄 | Note |" in text and "| 因缺值略過的案例 | c (列 4) |" in text and "Cost ≤ 10" in text


@pytest.mark.parametrize(("change", "message"), [
    ({"decision": "Grade"}, "TABLE_COLUMN_NOT_FOUND: Grade"),
    ({"classes": "good"}, "DRSA_CLASSES_INVALID"),
    ({"classes": "bad, good"}, "TABLE_VALUE_NOT_IN_LIST: E3 (medium)"),
    ({"criteria": [{"column": "Physics", "direction": "GAIN"}]}, "DRSA_ORDER_MISSING: Physics"),
    ({"criteria": [{"column": "Overall", "direction": "GAIN"}]}, "DRSA_CRITERION_INVALID: Overall"),
    ({"criteria": [{"column": "Student", "direction": "NONE"}]}, "DRSA_FIRST_COLUMN_IS_THE_NAME"),
    ({"table": STUDENTS.replace("S2", "S1")}, "TABLE_NAMES_REPEATED: A3"),
])
def test_drsa_names_the_mistake(change: dict[str, Any], message: str) -> None:
    assert refused("DRSA_RULES", **{"table": STUDENTS, **DRSA, **change}).startswith(message)


def test_a_wrong_rule_does_not_pass_the_second_look() -> None:
    values = {"table": STUDENTS, **DRSA}
    table = kind_drsa.read_table(given(**values))
    data = kind_drsa.dataset_of(table, kind_drsa.plan_of(table, values))
    found, _ = kind_drsa.DRSA.run(data, kind_drsa.DRSA.parse_parameters({}))
    wrong = {**found, "rules": [{**found["rules"][0], "conditions": found["rules"][3]["conditions"]}]}
    assert not kind_drsa._checks(wrong, data, ("a", "b"))[0].passed


# --- FCM --------------------------------------------------------------------------------------------------------------
def test_fcm_reaches_the_fixed_point_computed_by_hand() -> None:
    # A has no input: sig(0) = 0.5; B = sig(0.5 * 0.5).
    found = run("FCM_SIMULATION", table="x,需求,價格\n需求,0,0.5\n價格,0,0", start=start(需求="1", 價格="1"), **FCM)
    data = result(found)
    assert found.outcome is Outcome.COMPLETE and data["result"]["status"] == "FIXED_POINT"
    assert data["result"]["final_state"] == {"需求": 0.5, "價格": round(1 / (1 + math.exp(-0.25)), 10)}
    assert len(rows(found, "states.csv")) == data["result"]["iterations"] + 2


def test_fcm_says_when_there_is_no_single_answer() -> None:
    table = "x,A,B\nA,0,1\nB,-1,0"
    cycle = run("FCM_SIMULATION", table=table, start=start(A="1", B="0"), **{**FCM, "transfer": "TRIVALENT"})
    assert result(cycle)["result"]["period"] == 4 and "repeats exactly every 4 steps" in cycle.files["report.md"].decode()
    short = run("FCM_SIMULATION", table=table, start=start(A="1", B="0"), max_iterations="1", **FCM)
    assert short.outcome is Outcome.PARTIAL and "Undecided after 1 iterations" in short.files["report.md"].decode()


def test_fcm_keeps_a_fixed_concept() -> None:
    found = run("FCM_SIMULATION", table="x,A,B\nA,0,1\nB,0,0", start=start(A="0.5!", B="0"), steepness="2",
                **{**FCM, "transfer": "TANH"})
    assert result(found)["result"]["final_state"] == {"A": 0.5, "B": round(math.tanh(1.0), 10)}
    assert result(found)["parameters"]["clamped"] == ["A"]


@pytest.mark.parametrize(("first", "message"), [
    (start(A="1"), "FCM_START_MISSING: B"), (start(A="1", C="1"), "FCM_START_UNKNOWN: C"),
    (start(A="-1", B="1"), "FCM_START_OUT_OF_RANGE: A"), (start(A="x", B="1"), "TABLE_VALUE_NOT_A_NUMBER: A")])
def test_fcm_needs_a_start_for_every_concept(first: list[dict[str, str]], message: str) -> None:
    assert refused("FCM_SIMULATION", table="x,A,B\nA,0,1\nB,0,0", start=first, **FCM).startswith(message)


def test_zero_steepness_is_not_accepted() -> None:
    assert refused("FCM_SIMULATION", table="x,A,B\nA,0,1\nB,0,0", start=start(A="1", B="1"), steepness="0",
                   **FCM).startswith("WORK_NUMBER_INVALID: steepness")


# --- all --------------------------------------------------------------------------------------------------------------
def test_the_same_input_gives_the_same_bytes_and_text_stays_text() -> None:
    table = "x,=1+1,<b>|\n=1+1,0,2\n<b>|,1,0"
    first, second = (run("DEMATEL_ANALYSIS", table=table, language="en") for _ in range(2))
    assert first == second and rows(first, "factors.csv")[1][0] == "'=1+1"
    assert "<b>" not in first.files["report.md"].decode().replace("\\<", "")


def test_an_unknown_code_of_an_algorithm_stays_readable() -> None:
    with pytest.raises(ToolRefused) as caught, refusals():
        raise AlgorithmError("DRSA_SOMETHING_NEW")
    assert (caught.value.code, caught.value.where) == ("ALGORITHM_INPUT_NOT_ACCEPTED", "DRSA_SOMETHING_NEW")


def test_methods_without_an_implementation_are_not_offered() -> None:
    assert registry.discover().problems == ()
    assert not [name for name in registry.discover().kinds if any(word in name for word in ("DANP", "CHOQUET", "ROV"))]
    assert isinstance(given(), ToolInput)


def test_a_damped_swing_is_no_cycle_and_an_undecided_map_says_so() -> None:
    table = "x,A,B\nA,0,-0.7\nB,-0.7,0"
    chosen = {**FCM, "transfer": "TANH"}
    found = run("FCM_SIMULATION", table=table, start=start(A="0.8", B="0.8"), **chosen)
    assert result(found)["result"]["status"] == "FIXED_POINT" and found.outcome is Outcome.COMPLETE
    assert "no value changed by more than 1e-06" in found.files["report.md"].decode()
    slow = run("FCM_SIMULATION", table=table.replace("0.7", "1"), start=start(A="0.8", B="0.8"), max_iterations="500", **chosen)
    assert result(slow)["result"]["status"] == "MAX_ITERATIONS" and slow.outcome is Outcome.PARTIAL


def test_fcm_states_its_formula_and_refuses_a_rule_that_does_not_fit() -> None:
    values = {"table": "x,A,B\nA,0,1\nB,0,0", "start": start(A="1", B="0"), "language": "en", "update_rule": "RESCALED"}
    assert refused("FCM_SIMULATION", **values, transfer="TANH") == "FCM_RULE_NEEDS_0_TO_1"
    report = run("FCM_SIMULATION", **values, transfer="SIGMOID").files["report.md"].decode()
    assert "2A" in report and "1 / (1 + e^(−λx))" in report


def test_a_class_without_a_case_is_named_and_gives_no_rule() -> None:
    table = STUDENTS.replace(",medium\nS4", ",good\nS4").replace("S2,medium,medium,bad,medium", "S2,medium,medium,bad,bad")
    found = run("DRSA_RULES", table=table, **DRSA)
    data = result(found)
    assert data["parameters"]["classes_without_cases"] == ["medium"]
    assert {item["decision_class"] for item in data["result"]["approximations"]} == {"bad", "good"}
    assert all(rule["conditions"] for rule in data["result"]["rules"])
    assert "| Classes without a case (not used) | medium |" in found.files["report.md"].decode()
    same = STUDENTS.splitlines()[0] + "\nS1,good,good,good,good\nS2,bad,bad,bad,good"
    assert refused("DRSA_RULES", table=same, **DRSA) == "DRSA_ONE_CLASS_ONLY: good"


def test_dematel_checks_hold_near_a_matrix_without_a_solution_and_the_divisor_is_stated() -> None:
    found = run("DEMATEL_ANALYSIS", table="x,a,b\na,0,1\nb,0.9999999,0", language="en")
    assert found.outcome is Outcome.COMPLETE and all(item["passed"] for item in result(found)["checks"])
    assert "largest of all row sums and column sums" in found.files["report.md"].decode()


def test_no_number_is_a_negative_zero() -> None:
    assert (shown(-0.00001), shown(-0.5), shown(0.0)) == ("0.0000", "-0.5000", "0.0000")


@pytest.mark.parametrize(("cell", "code"), [("odd", "TABLE_VALUE_NOT_IN_LIST: B2 (odd)"), ('"go\nod"', "TABLE_TEXT_HAS_LINE_BREAK: B2"),
                                            ("x" * 65, "TABLE_TEXT_TOO_LONG: B2"),
                                            ("pass" + "word=hunter2hunter2", "WORK_TEXT_LOOKS_LIKE_A_KEY: table")])
def test_a_word_in_the_first_row_that_does_not_fit_is_named(cell: str, code: str) -> None:
    order = "" if "odd" not in cell else "bad, good"
    criteria = [{"column": "q", "direction": "GAIN" if order else "NONE", "order": order}]
    assert refused("DRSA_RULES", table=f"n,q,d\nA,{cell},lo\nB,good,hi", decision="d", classes="lo, hi", criteria=criteria,
                   missing="REJECT", language="en") == code


def test_fcm_does_not_call_a_slow_start_converged() -> None:
    values = {**FCM, "transfer": "TANH", "table": "x,A,B\nA,0,1\nB,1,0"}
    slow = run("FCM_SIMULATION", start=start(A="0.0015", B="0.0015"), steepness="1.0001", **values)
    assert slow.outcome is Outcome.PARTIAL and "Undecided after 100 iterations" in slow.files["report.md"].decode()
    fast = run("FCM_SIMULATION", start=start(A="0.0000001", B="0.0000001"), steepness="5", **values)
    assert fast.outcome is Outcome.COMPLETE and "| A | 0.0000 | 0.9999 |" in fast.files["report.md"].decode()
    assert refused("FCM_SIMULATION", start=start(A="0.0000000001", B="0"), **values) == "TABLE_VALUE_TOO_PRECISE: A"
