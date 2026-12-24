# SPDX-License-Identifier: AGPL-3.0-only
"""Helpers: a paired browser on http://localhost:8088 with a software authenticator, and one waiting result."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

import httpx
from fastapi.testclient import TestClient

from pados.acceptance_keys.local import LocalAcceptance
from pados.acceptance_keys.origins import local_verifier
from pados.acceptance_keys.registry import KeyRegistry
from pados.acceptance_keys.service import KeyService
from pados.config import Settings, get_settings
from pados.identity.audit import IdentityAudit
from pados.identity.store import IdentityStore
from pados.remote.approval import PendingDecision, RemoteApprovalBinding
from pados.remote.auth import RemoteActorRegistry
from pados.remote.jobs import RemoteJobController
from pados.remote.ledger import IntentLedger
from pados.remote.service import RemoteAuthorityPorts, RemoteOperationsService
from pados.remote.step_up import InMemoryStepUpStore, StepUpService
from tests.identity.identity_support import FakeClock, Harness
from tests.remote.presence_support import SoftwareAuthenticator

LOCALHOST = "http://localhost:8088"
DIGEST = "a" * 64
CANDIDATE = "candidate:one"
PROJECT = "00000000-0000-0000-0000-00000000000a"


def waiting(candidate: str = CANDIDATE, digest: str = DIGEST, project: str = PROJECT) -> PendingDecision:
    return PendingDecision(approval_ref=f"approval-{candidate.removeprefix('candidate:')}", run_id=candidate,
                           candidate_receipt_id=candidate, scope_id=project, scope_version=3, manifest_hash=digest,
                           semantic_state="ACCEPTED_PENDING_HUMAN_DECISION", classification="INTERNAL",
                           kind="RESULT_CANDIDATE", task_id="task:one")


@dataclass
class FakePorts:
    """What the decision path reads and writes; ``decisions`` are the results as they are now."""

    decisions: dict[str, PendingDecision] = field(default_factory=lambda: {CANDIDATE: waiting()})
    scope: int = 3
    recorded: list[RemoteApprovalBinding] = field(default_factory=list)
    committed: list[str] = field(default_factory=list)

    def current_decision(self, run_id: str) -> PendingDecision | None:
        return self.decisions.get(run_id)

    def presented_decision(self, approval_ref: str) -> PendingDecision | None:
        return next((item for item in self.decisions.values() if item.approval_ref == approval_ref), None)

    def scope_version(self, _scope: str) -> int:
        return self.scope

    def decide(self) -> Callable[[RemoteApprovalBinding], Awaitable[None]]:
        async def record(binding: RemoteApprovalBinding) -> None:
            self.recorded.append(binding)
        return record

    def commit(self) -> Callable[..., Awaitable[Any]]:
        async def commit(**values: Any) -> dict[str, str]:
            self.committed.append(str(values["candidate_ref"]))
            self.decisions.pop(str(values["candidate_ref"]))
            return {"status": "COMMITTED"}
        return commit


@dataclass
class Desk:
    """One installation as a browser sees it."""

    harness: Harness
    client: TestClient
    csrf: str
    ports: FakePorts
    key: SoftwareAuthenticator
    confirmed_keys: list[SoftwareAuthenticator] = field(default_factory=list)  # shared by all browsers of the desk

    @property
    def service(self) -> KeyService:
        directory = self.harness.store_dir
        return KeyService(KeyRegistry(IdentityStore(directory), clock=self.harness.clock),
                          IdentityAudit(directory, clock=self.harness.clock))

    def headers(self, origin: str = LOCALHOST) -> dict[str, str]:
        return {"Origin": origin, "X-PADOS-CSRF": self.csrf, "Sec-Fetch-Site": "same-origin"}

    def post(self, path: str, body: dict[str, Any] | None = None, *, origin: str = LOCALHOST) -> httpx.Response:
        return self.client.post(f"/identity/v1/{path}", headers=self.headers(origin), json=body)

    def register(self, key: SoftwareAuthenticator | None = None, label: str = "Laptop") -> httpx.Response:
        options = self.post("keys/registration-options")
        assert options.status_code == 200, options.text
        public_key = options.json()["public_key"]
        return self.post("keys", {"registration": (key or self.key).registration(public_key),
                                  "challenge": public_key["challenge"], "label": label})

    def confirmed(self, key: SoftwareAuthenticator | None = None) -> str:
        """The first key at the terminal; every further one with a key that counts already."""
        response = self.register(key)
        assert response.status_code == 200, response.text
        made = response.json()["key"]
        signer = self.signer()
        if signer is None:
            self.service.confirm(self.service.waiting(made["key_id"]), "tester")
        else:
            done = self.approve(made["key_id"], made["check_code"], signer)
            assert done.status_code == 200, done.text
        self.confirmed_keys.append(key or self.key)
        return str(made["key_id"])

    def signer(self) -> SoftwareAuthenticator | None:
        active = {item.credential_id for item in self.service.registry.active("owner", "localhost")}
        return next((item for item in self.confirmed_keys if item.descriptor()["credential_id"] in active), None)

    def approval(self, key_id: str, check_code: str) -> httpx.Response:
        return self.post(f"keys/{key_id}/approval/challenge", {"check_code": check_code})

    def approve(self, key_id: str, check_code: str, signer: SoftwareAuthenticator, **changed: Any) -> httpx.Response:
        issued = self.approval(key_id, check_code)
        assert issued.status_code == 200, issued.text
        return self.post(f"keys/{key_id}/approval", {
            "check_code": check_code, "challenge_id": issued.json()["challenge_id"],
            "assertion": signer.assertion(issued.json()["public_key"], **changed)})

    def challenge(self, candidate: str = CANDIDATE, digest: str = DIGEST, action: str = "APPROVE") -> httpx.Response:
        return self.post(f"results/{candidate}/challenge", {"action": action, "candidate_digest": digest})

    def decide(self, issued: dict[str, Any], assertion: dict[str, Any], *, candidate: str = CANDIDATE,
               digest: str = DIGEST, action: str = "APPROVE") -> httpx.Response:
        return self.post(f"results/{candidate}/decision", {
            "action": action, "candidate_digest": digest, "challenge_id": issued["challenge_id"], "assertion": assertion})

    def accept(self, **changed: Any) -> httpx.Response:
        issued = self.challenge()
        assert issued.status_code == 200, issued.text
        return self.decide(issued.json(), self.key.assertion(issued.json()["public_key"], **changed))


def decision_service(ports: FakePorts, clock: FakeClock, folder: Path) -> Callable[[Settings], RemoteOperationsService]:
    def build(settings: Settings) -> RemoteOperationsService:
        return RemoteOperationsService(
            registry=RemoteActorRegistry(()), reconstructor=cast(Any, None), staging=cast(Any, None),
            jobs=RemoteJobController(cast(Any, None)), ledger=IntentLedger(folder / "decisions.jsonl"),
            ports=cast(RemoteAuthorityPorts, ports),
            step_up=StepUpService(InMemoryStepUpStore(), local_verifier(settings), clock=clock))
    return build


def paired_browser(harness: Harness) -> tuple[TestClient, str]:
    client = harness.client("http://localhost:8088")
    paired = harness.pair(client, harness.mint(client), origin=LOCALHOST)
    assert paired.status_code == 200, paired.text
    return client, str(paired.json()["csrf_token"])


def open_desk(harness: Harness, folder: Path) -> Desk:
    ports = FakePorts()
    client, csrf = paired_browser(harness)
    registry = KeyRegistry(harness.app.state.pados_identity.store, clock=harness.clock)
    harness.app.state.pados_local_acceptance = LocalAcceptance(
        get_settings(), registry, decision_service(ports, harness.clock, folder))
    return Desk(harness, client, csrf, ports, SoftwareAuthenticator(origin=LOCALHOST))


def second_browser(desk: Desk) -> Desk:
    client, csrf = paired_browser(desk.harness)
    return replace(desk, client=client, csrf=csrf, key=SoftwareAuthenticator(origin=LOCALHOST))
