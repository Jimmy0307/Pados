# SPDX-License-Identifier: AGPL-3.0-only
"""Why a plan has no step: the reason that a person can do something about, and not only "nothing to run"."""
from __future__ import annotations

import pytest

from pados.work_management.plans import no_steps


def _left(*reasons: str) -> list[dict[str, object]]:
    return [{"task_id": str(place), "title": f"task {place}", "reason": reason, "waiting_for": []}
            for place, reason in enumerate(reasons)]


@pytest.mark.parametrize(("reasons", "code"), [
    ((), "PLAN_HAS_NO_STEPS"),
    (("DONE_BY_A_PERSON",), "PLAN_HAS_NO_STEPS"),
    (("DONE_BY_A_PERSON", "WAITS_FOR_A_TASK_LEFT_OUT"), "PLAN_HAS_NO_STEPS"),
    (("LOCAL_MODEL_NOT_READY",), "LOCAL_MODEL_NOT_READY"),
    (("DONE_BY_A_PERSON", "NO_LOCAL_MODEL_SEES_PICTURES", "WAITS_FOR_A_TASK_LEFT_OUT"), "NO_LOCAL_MODEL_SEES_PICTURES"),
    (("WAITS_FOR_ANOTHER_GOAL", "LOCAL_MODEL_NOT_READY"), "LOCAL_MODEL_NOT_READY"),
    (("WAITS_FOR_ANOTHER_GOAL",), "WAITS_FOR_ANOTHER_GOAL"),
])
def test_the_refusal_is_the_reason(reasons: tuple[str, ...], code: str) -> None:
    assert no_steps(_left(*reasons)).message == code


def test_a_missing_kind_of_work_is_named_with_its_task() -> None:
    assert no_steps(_left("WORK_KIND_NOT_AVAILABLE")).message == "WORK_KIND_NOT_AVAILABLE: task 0"
