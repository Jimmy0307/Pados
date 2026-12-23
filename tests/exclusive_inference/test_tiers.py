# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from typing import Any

import httpx
import pytest

from pados.exclusive_inference.evaluate import EVALUATION_SCHEMA, evaluate
from pados.exclusive_inference.tiers import Advice, Tier, Work, advise
from pados.local_intelligence.bench_tasks import BenchTask


def _measured(passed: int, total: int, category: str = "reasoning") -> dict[str, Any]:
    return {"schema": EVALUATION_SCHEMA, "categories": {category: {"passed": passed, "total": total}}}


@pytest.mark.parametrize(("work", "small", "large", "expected"), [
    (Work("reasoning", deterministic_tool="ruff"), None, None, Advice(Tier.TOOL, "DETERMINISTIC_TOOL_AVAILABLE")),
    (Work("reasoning"), _measured(5, 5), _measured(5, 5), Advice(Tier.SMALL_MODEL, "SMALL_MODEL_MEASURED_SUFFICIENT")),
    (Work("reasoning"), _measured(1, 5), _measured(5, 5),
     Advice(Tier.LARGE_MODEL_EXCLUSIVE, "LARGE_MODEL_MEASURED_SUFFICIENT")),
    (Work("reasoning", interactive=True), _measured(1, 5), _measured(5, 5),
     Advice(Tier.ESCALATION_REQUEST, "LARGE_MODEL_NOT_INTERACTIVE")),
    (Work("reasoning"), _measured(1, 5), _measured(1, 5),
     Advice(Tier.ESCALATION_REQUEST, "NO_LOCAL_MODEL_MEASURED_SUFFICIENT")),  # bigger is not assumed better
    (Work("reasoning"), None, None, Advice(Tier.ESCALATION_REQUEST, "NO_MEASURED_LOCAL_MODEL")),
    (Work("code"), _measured(5, 5), None, Advice(Tier.ESCALATION_REQUEST, "NO_MEASURED_LOCAL_MODEL")),
    (Work("reasoning"), _measured(1, 1), None,
     Advice(Tier.SMALL_MODEL, "SMALL_MODEL_MEASURED_SUFFICIENT", thin_evidence=True)),
])
def test_advice_follows_measurements(work: Work, small: Any, large: Any, expected: Advice) -> None:
    assert advise(work, small=small, large=large) == expected and expected.authority == "NONE"


def test_an_unknown_evaluation_format_is_refused() -> None:
    with pytest.raises(ValueError, match="EVALUATION_SCHEMA_UNSUPPORTED"):
        advise(Work("reasoning"), small={"schema": "other"}, large=None)


def test_a_failed_call_counts_as_a_failure_and_answers_are_not_kept() -> None:
    def call(task: BenchTask) -> dict[str, Any]:
        if task.task_id == "down":
            raise httpx.ConnectError("refused")
        return {"content": "private answer", "tokens_per_second": 10.0}

    tasks = [BenchTask(name, "reasoning", (), lambda _answer: (True, {})) for name in ("up", "down")]
    result = evaluate("m", call, tasks)
    assert (result["passed"], result["total"], result["categories"]) == (1, 2, {"reasoning": {"passed": 1, "total": 2}})
    assert "private answer" not in str(result) and result["tasks"][1]["failure"] == "ConnectError"
