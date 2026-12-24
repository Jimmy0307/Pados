# SPDX-License-Identifier: AGPL-3.0-only
"""Accept or reject a verified result in the Control Center, with a key of this computer.

The decision runs through the unchanged governed path of the Remote console (``RemoteOperationsService``): a challenge
that commits to the exact candidate digest, project, ScopeVersion, action and session; one user-verified assertion; a
single-use proof that is spent against the binding recomputed from current authority; then CAS. Only who asks differs:
the paired browser of the owner instead of a remote actor, and the owner's keys instead of a remote configuration.
"""
from __future__ import annotations

import asyncio
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pados.acceptance_keys.origins import RP_ID, local_verifier
from pados.acceptance_keys.registry import KeyRegistry
from pados.acceptance_keys.service import OWNER
from pados.config import Settings, lane_settings
from pados.control.security import token_hash
from pados.remote.approval import PendingDecision, RemoteApprovalOutcome
from pados.remote.auth import RemoteActor, RemoteActorRegistry, RemoteSession
from pados.remote.intent import RemoteIntentError
from pados.remote.service import RemoteOperationsService
from pados.remote.step_up import SESSION_TTL, StepUpError, StepUpService

CANDIDATE_PREFIX = "candidate:"
RESULT_NOT_WAITING = "RESULT_NOT_WAITING"
RESULT_CHANGED = "RESULT_CHANGED"
DECISION_NOT_STORED = "DECISION_NOT_STORED"
_STORED = frozenset({RemoteApprovalOutcome.COMMITTED.value, RemoteApprovalOutcome.REJECTED.value})
_NOT_STORED = {RemoteApprovalOutcome.NOT_PENDING_HUMAN_DECISION.value: RESULT_NOT_WAITING,
               RemoteApprovalOutcome.CANDIDATE_MISMATCH.value: RESULT_CHANGED,
               RemoteApprovalOutcome.SCOPE_VERSION_CHANGED.value: "APPROVAL_SCOPE_VERSION_STALE"}
_SESSION_MARGIN = timedelta(minutes=10)


def acceptance_directory(settings: Settings) -> Path:
    """Beside the identity store: ``<home>/data/local/acceptance`` in an installation."""
    return Path(settings.identity_store_dir).expanduser().resolve().parent / "acceptance"


class _NoControl:
    """Runs are paused and cancelled on their own pages. A decision about a result can reach none of them."""

    supports_pause = supports_cancel = False

    def exists(self, run_id: str) -> bool:
        return False

    def is_terminal(self, run_id: str) -> bool:
        return False

    def pause(self, run_id: str, actor_id: str) -> bool:
        return False

    def resume(self, run_id: str) -> bool:
        return False

    def request_cancel(self, run_id: str, actor_id: str) -> bool:
        return False


def live_service(settings: Settings) -> RemoteOperationsService:
    """The governed decision service on this installation's own databases; it can start, stage and control nothing."""
    from pados.product_loop.state import P6_19BStateGateway
    from pados.remote.context import RemoteContextReconstructor
    from pados.remote.jobs import RemoteJobController
    from pados.remote.ledger import IntentLedger
    from pados.remote.live import LiveRemotePorts
    from pados.remote.staging import StagingArea
    from pados.remote.step_up import PostgresStepUpStore
    from pados.state_proof import ObjectStore, StateProofService
    from pados.state_proof.service import build_proof_engine

    proof = build_proof_engine(lane_settings(settings, settings.product_database_name).database_url)
    operational = build_proof_engine(lane_settings(settings, settings.operational_database_name).database_url)
    objects = ObjectStore(Path(settings.product_object_root).expanduser().resolve())
    directory = acceptance_directory(settings)
    ports = LiveRemotePorts(gateway=P6_19BStateGateway(StateProofService(proof, objects), operational),
                            operational_engine=operational, presentation_dir=directory / "decision-presentations")
    return RemoteOperationsService(
        registry=RemoteActorRegistry(()),
        reconstructor=RemoteContextReconstructor(semantic_source=lambda _project: None,
                                                 workspace_resolver=lambda _project: None),
        staging=StagingArea(directory / "staging", project_ceiling=lambda _project: None),
        jobs=RemoteJobController(_NoControl()), ledger=IntentLedger(directory / "decisions.jsonl"),
        ports=ports, step_up=StepUpService(PostgresStepUpStore(operational), local_verifier(settings)))


@dataclass(frozen=True)
class _Bound:
    session_id: str
    expires_at: datetime


@dataclass
class LocalAcceptance:
    settings: Settings
    keys: KeyRegistry
    build: Callable[[Settings], RemoteOperationsService] = live_service
    _service: RemoteOperationsService | None = field(default=None, init=False)
    _sessions: dict[str, _Bound] = field(default_factory=dict, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def _base(self) -> RemoteOperationsService:
        with self._lock:
            if self._service is None:
                self._service = self.build(self.settings)
            return self._service

    def _step_up(self, base: RemoteOperationsService) -> StepUpService:
        if base.step_up is None:
            raise StepUpError("APPROVAL_STEP_UP_NOT_CONFIGURED")
        return base.step_up

    def _session_id(self, base: RemoteOperationsService, holder: str) -> str:
        """The step-up session of one browser session, kept in this process: a restart ends an open ceremony."""
        step_up = self._step_up(base)
        now = step_up.clock()
        with self._lock:
            self._sessions = {key: item for key, item in self._sessions.items() if item.expires_at > now + _SESSION_MARGIN}
            bound = self._sessions.get(holder)
            if bound is None:
                opened = step_up.open_session(OWNER)
                bound = _Bound(str(opened["session_id"]), now + SESSION_TTL)
                self._sessions[holder] = bound
            return bound.session_id

    def _prepared(self, holder: str, candidate_id: str, digest: str
                  ) -> tuple[RemoteOperationsService, RemoteSession, PendingDecision]:
        base = self._base()
        if not candidate_id.startswith(CANDIDATE_PREFIX):
            raise RemoteIntentError(RESULT_NOT_WAITING)
        decision = base.ports.current_decision(candidate_id)
        if decision is None:
            raise RemoteIntentError(RESULT_NOT_WAITING)
        if not secrets.compare_digest(decision.manifest_hash.encode(), digest.encode()):
            raise RemoteIntentError(RESULT_CHANGED)  # the page shows something else than what would be decided
        owner = RemoteActor(
            actor_id=OWNER, credential_hash=token_hash(secrets.token_urlsafe(32)),  # nobody can sign in as this actor
            projects=frozenset({decision.scope_id}), may_approve=True,
            presence_credentials=tuple(item.credential() for item in self.keys.active(OWNER, RP_ID)))
        session = RemoteSession(actor=owner, session_id=self._session_id(base, holder), server_bound=True)
        return replace(base, registry=RemoteActorRegistry((owner,))), session, decision

    def last_sign_count(self, credential_id: str) -> int:
        """The highest counter that a decision recorded for this key."""
        return self._step_up(self._base()).store.last_sign_count(credential_id)

    def challenge(self, holder: str, candidate_id: str, digest: str, action: str) -> dict[str, Any]:
        service, session, decision = self._prepared(holder, candidate_id, digest)
        return service.issue_step_up(session, decision.approval_ref, action)

    def decide(self, holder: str, candidate_id: str, digest: str, action: str, challenge_id: str,
               assertion: Mapping[str, Any], verified: Callable[[], None]) -> dict[str, Any]:
        """Check the assertion and spend its proof at once: the proof never leaves this process."""
        service, session, decision = self._prepared(holder, candidate_id, digest)
        proof = service.verify_step_up(session, decision.approval_ref, challenge_id, assertion)
        verified()
        # Again from the registry and the current result: a key that was revoked in this moment does not count.
        service, session, decision = self._prepared(holder, candidate_id, digest)
        result = asyncio.run(service.submit(session, {
            "intent_id": f"control-center:{challenge_id}", "intent_type": action, "project_id": decision.scope_id,
            "target_run_id": decision.run_id, "approval_ref": decision.approval_ref, "step_up_proof": proof["proof_ref"]}))
        if result["outcome"] not in _STORED:  # for example somebody else decided at the same moment: no success
            raise RemoteIntentError(_NOT_STORED.get(result["outcome"], DECISION_NOT_STORED))
        return {"outcome": result["outcome"], "candidate_id": candidate_id, "candidate_digest": decision.manifest_hash,
                "presence_method": result.get("presence_method"), "binding_hash": result.get("binding_hash")}
