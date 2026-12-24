# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811 - the live product loop fixture is imported by name and requested as a test parameter
"""A result accepted in the Control Center with a registered key, on both PostgreSQL lanes. SOFTWARE authenticator."""
from __future__ import annotations

import copy
import json
import secrets
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.acceptance_keys import origins
from pados.acceptance_keys.local import LocalAcceptance
from pados.acceptance_keys.registry import KeyRegistry
from pados.acceptance_keys.routes import mount_acceptance_keys
from pados.acceptance_keys.service import KeyService
from pados.control.security import token_hash
from pados.control.work_projection import project_work
from pados.identity.audit import IdentityAudit
from pados.identity.routes import mount_identity
from pados.identity.store import IdentityStore
from pados.work_management.decisions import decision_queue
from tests.integration.test_final_convergence_product_loop_postgres import Live, _run_task, _submit, live, pytestmark
from tests.remote.presence_support import SoftwareAuthenticator

__all__ = ["live", "pytestmark"]
ORIGIN = "http://localhost:8088"


class Page:
    """The Control Center at localhost, paired, with one confirmed key."""

    def __init__(self, live: Live, directory: Path) -> None:
        self.settings = live.settings.model_copy(update={
            "identity_sessions_enabled": True, "identity_store_dir": str(directory), "api_port": 8088,
            "identity_allowed_origins": ORIGIN, "control_api_token_hash": token_hash(secrets.token_urlsafe(32))})
        app = FastAPI()
        mount_identity(app, self.settings)
        mount_acceptance_keys(app, self.settings)
        self.app = app
        self.keys = KeyService(KeyRegistry(IdentityStore(directory)), IdentityAudit(directory))
        self.pair()

    def pair(self) -> None:
        self.key = SoftwareAuthenticator(origin=ORIGIN)
        self.client = TestClient(self.app, base_url=ORIGIN, client=("127.0.0.1", 50000))
        identity = self.app.state.pados_identity
        code = identity.mint_pairing_code("Test").code
        paired = self.client.post("/identity/v1/pair", headers={"Origin": ORIGIN}, json={"pairing_code": code, "device_label": "Test"})
        assert paired.status_code == 200, paired.text
        self.headers = {"Origin": ORIGIN, "X-PADOS-CSRF": paired.json()["csrf_token"]}

    def second(self) -> Page:
        """Another browser with its own session and its own key, which the first key approves."""
        other = copy.copy(self)
        other.pair()
        made = other.offer()
        path = f"keys/{made['key_id']}/approval"
        issued = self.post(f"{path}/challenge", {"check_code": made["check_code"]}).json()
        done = self.post(path, {"check_code": made["check_code"], "challenge_id": issued["challenge_id"],
                                "assertion": self.key.assertion(issued["public_key"])})
        assert done.status_code == 200, done.text
        return other

    def post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        return self.client.post(f"/identity/v1/{path}", headers=self.headers, json=body)

    def offer(self) -> dict[str, Any]:
        options = self.post("keys/registration-options").json()["public_key"]
        made = self.post("keys", {"registration": self.key.registration(options), "challenge": options["challenge"], "label": "Test"})
        assert made.status_code == 200, made.text
        return dict(made.json()["key"])

    def register(self) -> None:
        self.keys.confirm(self.keys.waiting(self.offer()["key_id"]), "tester")

    def signed(self, candidate: str, digest: str, action: str = "APPROVE") -> dict[str, Any]:
        issued = self.post(f"results/{candidate}/challenge", {"action": action, "candidate_digest": digest})
        assert issued.status_code == 200, issued.text
        return {"action": action, "candidate_digest": digest, "challenge_id": issued.json()["challenge_id"],
                "assertion": self.key.assertion(issued.json()["public_key"])}

    def decide(self, candidate: str, body: dict[str, Any]) -> Any:
        return self.post(f"results/{candidate}/decision", body)


@pytest.fixture
def page(live: Live, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Page]:
    monkeypatch.setattr(origins, "_OURS", {8088: True})
    yield Page(live, tmp_path / "identity")


def _waiting(live: Live, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    candidate = str(_submit(live, _run_task(live, monkeypatch)["loop_id"])["candidate_id"])
    with Session(live.op_engine) as session:
        item, = [row for row in decision_queue(session, None, live.project_id)["items"] if row["kind"] == "RESULT"]
        shown, = project_work(session, live.project_id)["candidates"]
    assert item["where"] == "SECURITY_KEY" and item["evidence"]["candidate_id"] == candidate
    assert shown["candidate_digest"] == item["evidence"]["candidate_digest"]
    return candidate, str(item["evidence"]["candidate_digest"])


def _decisions(live: Live, candidate: str) -> list[dict[str, Any]]:
    with Session(live.op_engine) as session:
        return [dict(row) for row in session.execute(text(
            "SELECT decision, proof_id, actor_id FROM result_acceptance_decisions WHERE candidate_id = :c"),
            {"c": candidate}).mappings()]


def test_a_result_is_accepted_once_with_the_registered_key(live: Live, page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    candidate, digest = _waiting(live, monkeypatch)
    refused = page.post(f"results/{candidate}/challenge", {"action": "APPROVE", "candidate_digest": digest})
    assert refused.status_code == 403 and "NOT_ENROLLED" in refused.text
    page.register()
    other = page.post(f"results/{candidate}/challenge", {"action": "APPROVE", "candidate_digest": "0" * 64})
    assert other.status_code == 409 and "RESULT_CHANGED" in other.text
    body = page.signed(candidate, digest)
    done = page.decide(candidate, body)
    assert done.status_code == 200 and done.json()["outcome"] == "COMMITTED", done.text
    decided, = _decisions(live, candidate)
    assert decided["decision"] == "APPROVE" and decided["proof_id"] and decided["actor_id"] == "owner"
    assert page.decide(candidate, body).status_code == 409  # a replay of the whole request
    assert len(_decisions(live, candidate)) == 1
    with Session(live.op_engine) as session:
        proposed = session.execute(text("SELECT count(*) FROM memory_records WHERE project_id = CAST(:p AS uuid) "
                                        "AND source_type = 'accepted_result'"), {"p": live.project_id}).scalar_one()
        assert proposed == 1
        assert decision_queue(session, None, live.project_id)["items"] == []


def test_two_tabs_at_the_same_moment_give_one_decision(live: Live, page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    candidate, digest = _waiting(live, monkeypatch)
    page.register()
    bodies = [page.signed(candidate, digest), page.signed(candidate, digest, "REJECT")]
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda body: page.decide(candidate, body), bodies))
    assert sorted(answer.status_code == 200 for answer in answers) == [False, True], [a.text for a in answers]
    assert len(_decisions(live, candidate)) == 1


def test_two_people_at_the_same_moment_give_one_decision(live: Live, page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    """One approves and one rejects, each with an own session and an own key; both proofs are good."""
    candidate, digest = _waiting(live, monkeypatch)
    page.register()
    other = page.second()
    both = ((page, page.signed(candidate, digest)), (other, other.signed(candidate, digest, "REJECT")))
    together = Barrier(2)

    def decide(item: tuple[Page, dict[str, Any]]) -> Any:
        together.wait(timeout=30)
        return item[0].decide(candidate, item[1])

    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(decide, both))
    won = [body["action"] for (_who, body), answer in zip(both, answers, strict=True) if answer.status_code == 200]
    decided, = _decisions(live, candidate)
    assert won == [decided["decision"]], [answer.text for answer in answers]
    lost = next(answer for answer in answers if answer.status_code != 200)
    assert lost.status_code in {403, 409}, lost.text
    with Session(live.op_engine) as session:
        proposed = session.execute(text("SELECT count(*) FROM memory_records WHERE project_id = CAST(:p AS uuid) "
                                        "AND source_type = 'accepted_result'"), {"p": live.project_id}).scalar_one()
    assert proposed == (1 if won == ["APPROVE"] else 0)
    ends = {row["subject_id"]: row["outcome"] for row in _spooled(page) if row["event_type"] == "RESULT_DECIDED"}
    assert ends.pop(f"owner/{won[0]}/{candidate}") == "SUCCEEDED"  # the loser is there too, unless it lost before the check
    assert set(ends.values()) <= {"REFUSED"} and all(name.endswith(candidate) for name in ends), ends


def test_a_restart_ends_an_open_ceremony_and_a_new_one_works(live: Live, page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    candidate, digest = _waiting(live, monkeypatch)
    page.register()
    old = page.signed(candidate, digest)
    page.app.state.pados_local_acceptance = LocalAcceptance(page.settings, page.keys.registry)
    assert page.decide(candidate, old).status_code == 403 and _decisions(live, candidate) == []
    assert page.decide(candidate, page.signed(candidate, digest, "REJECT")).json()["outcome"] == "REJECTED"


def test_every_step_is_in_the_identity_audit(live: Live, page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    candidate, digest = _waiting(live, monkeypatch)
    page.register()
    assert page.decide(candidate, page.signed(candidate, digest)).status_code == 200
    names = [row.get("event_type") for row in _spooled(page)]
    for wanted in ("KEY_REGISTERED", "KEY_CONFIRMED", "STEP_UP_REQUESTED", "STEP_UP_VERIFIED", "RESULT_DECIDED"):
        assert wanted in names, names


def _spooled(page: Page) -> list[dict[str, Any]]:
    path = Path(page.settings.identity_store_dir) / "audit" / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
