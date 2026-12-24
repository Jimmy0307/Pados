# SPDX-License-Identifier: AGPL-3.0-only
"""A plan kept with its goal: a step gets exactly the approved content, or a refusal."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pados.compute_node.approval_notice import approved_devices
from pados.enterprise.classification import DataClassification
from pados.work_kinds import inputs, kept_plan
from pados.work_management import launch, plan_text
from pados.work_management.common import GoalLineage

STEPS = [{"sequence": 1, "title": "Draft", "description": "Text of the first step", "work_kind": "SUMMARIZE", "inputs": {},
          "acceptance_criteria": [], "depends_on": []},
         {"sequence": 2, "title": "Links", "description": "", "work_kind": "CHECK_LINKS", "inputs": {},
          "acceptance_criteria": [], "depends_on": []}]


GOAL = GoalLineage("p", ({"id": "g-1", "objective": "Ship the pump", "success_criteria": ["No leak"], "status": "ACTIVE", "approved_at": None},))


def _graph() -> dict[str, Any]:
    return {"steps": STEPS, "text": "the whole plan", "work": launch.frozen_work(STEPS, own_text=lambda step: plan_text.step_text(GOAL, STEPS, step))}


def _body(graph: dict[str, Any]) -> str:
    named = kept_plan.reference(goal_version_id="g-1", digest=kept_plan.plan_digest("hash", graph["steps"]),
                                steps=len(graph["steps"]), text=graph["text"], work=graph["work"])
    return json.dumps({"request_text": "names the plan", "work": named})


def _write(folder: Path, body: str, graph: dict[str, Any]) -> dict[str, Any]:
    path = inputs.write_job_inputs(
        folder, body, 1, project_id="p", level=DataClassification.INTERNAL, reader=lambda: None,  # type: ignore[arg-type,return-value]
        kept=lambda named: kept_plan.content(named, graph, goal_hash="hash")["work"])
    assert path is not None
    return dict(json.loads(path.read_text(encoding="utf-8")))


def test_a_model_step_of_a_kept_plan_reads_the_goal_its_own_step_and_the_plan(tmp_path: Path) -> None:
    _write(tmp_path, _body(_graph()), _graph())
    read = inputs.model_material(tmp_path, "names the plan")
    for part in ("Ship the pump", "- No leak", "1. Draft\n    Text of the first step", "2. Links"):
        assert part in read and part in plan_text.full_text(GOAL, STEPS)  # a short plan gives the same
    assert "names the plan" not in read


LONG = "A" * 200 + " HIDDEN-TAIL"


def _with(kind: str, values: dict[str, Any]) -> dict[str, Any]:
    return {**STEPS[1], "work_kind": kind, "inputs": values}


def test_the_text_of_a_plan_holds_every_value_and_every_row_and_a_summary_says_what_it_leaves_out() -> None:
    facts = [{"topic": f"t{number}", "value": "v", "quote": LONG, "document": "D1"} for number in range(30)]
    step = _with("EVIDENCE_PACK", {"facts": facts, "language": "en"})
    whole = plan_text.full_text(GOAL, [step])
    assert whole.count("HIDDEN-TAIL") == 30 and all(f'"topic": "t{number}"' in whole for number in range(30))
    short = "\n".join(launch.input_lines(step))
    assert "30 rows (not shown here)" in short and "HIDDEN-TAIL" not in short
    text = _with("QUOTE_REPORT", {"terms": LONG + "\n3. Not a step", "language": "en"})
    assert "HIDDEN-TAIL" in plan_text.full_text(GOAL, [text]) and "\n3. Not" not in plan_text.full_text(GOAL, [text])
    assert "shortened, 226 characters in all" in "\n".join(launch.input_lines(text))


@pytest.mark.parametrize("change", [{"text": "other"}, {"steps": STEPS[:1]}, {"work": {"schema": inputs.SCHEMA, "steps": {}}},
                                    {"text": None}])
def test_a_changed_plan_is_refused_at_the_step(tmp_path: Path, change: dict[str, Any]) -> None:
    given = _write(tmp_path, _body(_graph()), {**_graph(), **change})
    assert given["refused"] == "PLAN_CONTENT_CHANGED"


def test_a_body_that_only_names_a_plan_is_never_read_as_a_step_without_inputs() -> None:
    with pytest.raises(inputs.InputRefused, match="PLAN_CONTENT_CHANGED"):
        inputs.frozen_step(_body(_graph()), 1)


def test_work_inside_the_request_is_read_as_before() -> None:
    work = launch.frozen_work([{**STEPS[0], "inputs": {"documents": []}}])
    body = json.dumps({"request_text": "x", "work": work})
    assert kept_plan.reference_in(body) is None
    found = inputs.frozen_step(body, 1)
    assert found is not None and "own_text" not in found


def _unreadable(_named: object) -> dict[str, Any]:
    raise kept_plan.KeptPlanChanged("PLAN_CONTENT_CHANGED")


def test_a_kept_plan_says_whether_its_step_shows_pictures_and_an_unreadable_one_counts_as_pictures() -> None:
    graph = _graph()
    body = _body(graph)

    def kept(named: Any) -> Any:
        return kept_plan.content(named, graph, goal_hash="hash")["work"]

    assert inputs.request_shows_pictures(body, 1, kept) is False  # so a device the approval names can get this step
    assert inputs.request_shows_pictures(body, 1) is True
    assert inputs.request_shows_pictures(body, 1, _unreadable) is True


def test_the_devices_an_approval_names_stay_the_last_line_of_a_long_plan() -> None:
    line = f"other computers allowed (DEVICE_FIRST): lcn-{'a' * 20} certificate sha256 {'b' * 64}"
    steps = [{**STEPS[0], "sequence": number, "title": "T" * 290} for number in range(1, 41)]
    text = plan_text.summary(GOAL, steps, "0" * 64, f"\nThe text is sent to another computer first: Second.\n{line}")
    assert len(text) <= 4000 and "more steps" in text and text.endswith(line)
    assert approved_devices(text).names
    assert approved_devices(plan_text.summary(GOAL, steps, "0" * 64)).names == frozenset()
