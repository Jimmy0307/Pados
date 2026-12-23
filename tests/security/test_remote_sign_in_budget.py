# SPDX-License-Identifier: AGPL-3.0-only
"""F-12: a run of wrong remote proofs is stopped, without giving a stranger a way to lock the owner out."""
from __future__ import annotations

from pathlib import Path

import pytest

from pados.remote.sign_in_budget import MAX_KEYS, SignInBudget, source_key
from pados.remote.routes import ACTOR_HEADER, PROOF_HEADER
from tests.remote.remote_slice_support import build_slice


class _Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_the_budget_of_one_address_and_actor_refills_with_the_window() -> None:
    clock = _Clock()
    budget = SignInBudget(clock=clock)
    assert [budget.failed("192.0.2.1", "owner") for _ in range(10)] == [False] * 9 + [True]
    assert budget.retry_after("192.0.2.1", "owner") is not None
    assert budget.retry_after("192.0.2.1", "other") is None
    assert budget.retry_after("192.0.2.2", "owner") is None  # the owner's own device is not locked out
    clock.now += 301
    assert budget.retry_after("192.0.2.1", "owner") is None


def test_trying_many_names_uses_up_the_budget_of_the_address() -> None:
    budget = SignInBudget(clock=_Clock())
    for number in range(40):
        budget.failed("192.0.2.1", f"name-{number}")
    assert budget.retry_after("192.0.2.1", "never-tried") is not None


def test_memory_is_bounded() -> None:
    budget = SignInBudget(clock=_Clock())
    for number in range(MAX_KEYS + 50):
        budget.failed(f"source-{number}", "x" * 5000)
    assert len(budget._failures) == MAX_KEYS
    assert max(len(name) for _, name in budget._failures) < 200


@pytest.mark.parametrize(("address", "expected"), [
    ("192.0.2.7", "192.0.2.7"), ("::ffff:192.0.2.7", "192.0.2.7"), ("fd7a::1", "fd7a::/64"),
    ("fd7a::ffff:1%eth0", "fd7a::/64"), (None, "unknown"), ("testclient", "unknown")])
def test_an_ipv6_device_cannot_change_its_address_to_get_a_new_budget(address: str | None, expected: str) -> None:
    assert source_key(address) == expected


def test_twenty_wrong_proofs_close_the_listener_to_that_address(tmp_path: Path) -> None:
    remote = build_slice(tmp_path)
    wrong = {ACTOR_HEADER: "owner", PROOF_HEADER: "0" * 32}
    answers = [remote.client.get("/remote/v1/attention", headers=wrong) for _ in range(20)]
    assert [answer.status_code for answer in answers] == [401] * 10 + [429] * 10
    refused = remote.client.get("/remote/v1/attention", headers=remote.owner_headers)
    assert refused.status_code == 429 and refused.json()["detail"] == "REMOTE_RATE_LIMITED"
    assert int(refused.headers["Retry-After"]) > 0
    assert remote.client.get("/remote/v1/attention", headers=remote.viewer_headers).status_code == 200


def test_a_request_without_a_proof_is_not_a_guess(tmp_path: Path) -> None:
    remote = build_slice(tmp_path)
    assert {remote.client.get("/remote/v1/attention").status_code for _ in range(50)} == {401}
    assert remote.client.get("/remote/v1/attention", headers=remote.owner_headers).status_code == 200
