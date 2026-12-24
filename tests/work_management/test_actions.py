# SPDX-License-Identifier: AGPL-3.0-only
"""Only actions the backend accepts are offered, with the authority their route asks for."""
from __future__ import annotations

import pytest

from pados.identity.scopes import SESSION_ALLOWED, SESSION_DENIED
from pados.work_management.actions import TERMINAL, cause_code, job_actions, loop_actions


def names(status: str, **options: object) -> list[str]:
    return [item["id"] for item in loop_actions("L", status, **options)]  # type: ignore[arg-type]


def test_the_actions_per_state() -> None:
    assert names("READY") == ["start", "cancel"]
    assert names("RUNNING") == ["step", "pause", "cancel"]
    assert names("RUNNING", stale=True) == ["reconcile", "pause", "cancel"]
    assert names("BLOCKED") == ["cancel"]
    assert names("FAILED_RECOVERABLE", code="STEP_VALIDATION_FAILED") == ["resume", "cancel"]
    assert names("WAITING_HUMAN", code="KIND_PARTIAL", files=True) == ["close", "resume", "cancel"]
    assert names("PAUSED", files=True) == ["resume", "cancel"]
    assert all(names(status) == [] for status in TERMINAL)


@pytest.mark.parametrize("code", ["APPROVAL_EXPIRED", "APPROVAL_REVOKED", "ITERATION_LIMIT_REACHED"])
def test_resume_is_not_offered_when_it_can_only_stop_again(code: str) -> None:
    assert names("WAITING_HUMAN", code=code) == ["cancel"]


def test_the_stated_authority_is_the_one_of_the_route() -> None:
    offered = [item for status in ("READY", "RUNNING", "PAUSED") for item in loop_actions("{loop_id}", status)]
    offered += loop_actions("{loop_id}", "WAITING_HUMAN", files=True)
    offered += [item for item in loop_actions("{loop_id}", "RUNNING", stale=True)]
    offered += job_actions("{job_id}", "RUNNING")
    for item in offered:
        key = (item["method"], item["path"])
        assert key in (SESSION_ALLOWED if item["authority"] == "SESSION" else SESSION_DENIED), key
    assert job_actions("J", "SUCCEEDED") == []


@pytest.mark.parametrize(("status", "reason", "job", "code"), [
    ("FAILED_RECOVERABLE", "validation failed", "COMMAND_FAILED", "COMMAND_FAILED"),
    ("FAILED_RECOVERABLE", "validation failed", None, "STEP_VALIDATION_FAILED"),
    ("FAILED_RECOVERABLE", "max iterations exhausted", "COMMAND_FAILED", "ITERATION_LIMIT_REACHED"),
    ("WAITING_HUMAN", "APPROVAL_REVOKED", None, "APPROVAL_REVOKED"),
    ("PAUSED", None, None, "PAUSED_BY_OPERATOR"),
    ("PAUSED", "some new sentence", None, "PAUSED_BY_OPERATOR"),
])
def test_the_cause_is_a_stable_code(status: str, reason: str | None, job: str | None, code: str) -> None:
    assert cause_code(status, reason, job) == code
