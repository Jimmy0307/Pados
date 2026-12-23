# SPDX-License-Identifier: AGPL-3.0-only
"""Nothing but a person at a terminal answers a proposed decision."""
from __future__ import annotations

from uuid import uuid4

from typer.testing import CliRunner

from pados.cli.main import app


def test_a_pipe_cannot_answer_a_decision() -> None:
    result = CliRunner().invoke(app, ["memory", "decision-answer", "--decision-id", str(uuid4()), "--approve",
                                      "--rationale", "because"], input="y\n")
    assert result.exit_code == 1 and "DECISION_NEEDS_A_PERSON" in result.output


def test_the_placeholder_is_not_a_reason() -> None:
    result = CliRunner().invoke(app, ["memory", "decision-answer", "--decision-id", str(uuid4()), "--reject",
                                      "--rationale", "..."])
    assert result.exit_code == 2
