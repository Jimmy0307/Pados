# SPDX-License-Identifier: AGPL-3.0-only
"""The WebAuthn acceptance reads the rows that a real governed acceptance writes (software authenticator: simulated)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.external_integrations.integrations_support import script
from tests.integration.test_final_convergence_product_loop_postgres import (  # noqa: F401 - live is a fixture
    OPERATIONAL,
    Live,
    _decide,
    _run_task,
    _step_up,
    _submit,
    live,
)
from tests.remote.presence_support import ORIGIN

pytestmark = pytest.mark.skipif(
    not OPERATIONAL, reason="DATABASE_INTEGRATION_SUITE: set PADOS_TEST_OPERATIONAL_DATABASE")


def test_only_an_acceptance_after_the_start_is_found(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    people, base = script("external_people"), script("external_evidence")
    context = base.Context(live.settings, None, str)
    start = datetime.now(UTC)
    candidate_id = _submit(live, _run_task(live, monkeypatch)["loop_id"])["candidate_id"]
    attention = live.client.get("/remote/v1/attention", headers=live.headers).json()
    (waiting,) = [row for row in attention["waiting_approval"] if row["run_id"] == candidate_id]
    headers, proof = _step_up(live, waiting["approval_ref"])
    assert people.latest_acceptance(context, start) is None  # a confirmed device alone accepts nothing

    assert _decide(live, headers, waiting["approval_ref"], candidate_id, proof).status_code == 200
    row: dict[str, Any] | None = people.latest_acceptance(context, start)
    assert row is not None and row["presence_method"] == people.PRESENCE_METHOD
    assert people.signed_origin(row["assertion_client_data"]) == ORIGIN
    assert people.latest_acceptance(context, datetime.now(UTC) + timedelta(seconds=5)) is None
