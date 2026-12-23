# SPDX-License-Identifier: AGPL-3.0-only
"""Builds the two existing adapters from the owner's settings and runs their governed services.

The gate, the receipts and the session binding are those of ``pados.capability_loop``. What this module adds is the
authorisation the gate asks for: the projects and the data level a person set at the terminal, read again each time.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from pydantic import ValidationError

from pados.capability.model import (
    AdapterDescriptor,
    CapabilityDescriptor,
    CapabilityFamily,
    Determinism,
    Distribution,
    LicenseInfo,
    LifecycleState,
    Modality,
    VerificationMethod,
)
from pados.capability_loop.adapters.openmaic_http import OPENMAIC_PROVIDER_ID, OpenMaicLearningProvider
from pados.capability_loop.adapters.rea_mcp import REA_PROVIDER_ID
from pados.capability_loop.binding_authority import BindingAuthorityError
from pados.capability_loop.contracts import (
    DiscoveryOutcome,
    DiscoveryRequest,
    FailureCode,
    ProviderHealth,
    ProviderStatus,
)
from pados.capability_loop.discovery import DiscoveryService
from pados.capability_loop.gate import TargetRegistration
from pados.capability_loop.learning import LearningService
from pados.capability_loop.learning_contracts import LearningRequest
from pados.capability_loop.receipts import OperationReceipt
from pados.capability_loop.store import LoopStore, LoopStoreError
from pados.capability_loop_runtime.binding import anchored_session_binding_authority
from pados.connectivity.requirements import NetworkRequirement
from pados.enterprise.classification import DataClassification
from pados.execution.context import canonical_hash
from pados.extensions.store import ExtensionError
from pados.external_runtimes.config import (
    OpenMaicRuntime,
    ReaRuntime,
    RuntimeName,
    RuntimeStore,
    openmaic_ready,
    rea_ready,
)
from pados.identity.fs_security import make_private_directory
from pados.mcp_gateway.containment import run_worker
from pados.mcp_gateway.http_client import IDENTITY
from pados.mcp_server.data import ProjectFacts

EVIDENCE = "NOT_LIVE_VALIDATED"
REA_SECONDS = 180.0
OPENMAIC_SECONDS = 60.0
MAX_HTTP_BYTES = 1024 * 1024
_REA_WORKER = Path(__file__).with_name("rea_worker.py")


def _capability(identity: str, family: CapabilityFamily, operation: str, contracts: tuple[str, str], modality: Modality,
                level: DataClassification) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        capability_id=identity, version="1", family=family, operation=operation, input_contract=contracts[0],
        output_contract=contracts[1], determinism=Determinism.PROBABILISTIC, modalities=(modality,),
        max_classification=level, network_requirement=NetworkRequirement.LOCAL_ONLY, lifecycle=LifecycleState.EXPERIMENTAL,
        verification=(VerificationMethod.HUMAN_REVIEW,))


def _adapter(adapter_id: str, identity: str, backend: str, level: DataClassification) -> AdapterDescriptor:
    return AdapterDescriptor(
        adapter_id=adapter_id, capability_id=identity, version="1", backend=backend, determinism=Determinism.PROBABILISTIC,
        max_classification=level, network_requirement=NetworkRequirement.LOCAL_ONLY, lifecycle=LifecycleState.EXPERIMENTAL,
        license=LicenseInfo(spdx="MIT", distribution=Distribution.RUNTIME_OPTIONAL))


INSPECTION, LEARNING = "BINARY_INSPECTION", "ADAPTIVE_LEARNING"


class ContainedRea:
    """``CapabilityDiscoveryProvider``: the REA adapter inside the container that also holds REA itself."""

    provider_id = REA_PROVIDER_ID

    def __init__(self, runtime: ReaRuntime, timeout_seconds: float = REA_SECONDS) -> None:
        self._runtime, self._timeout = runtime, timeout_seconds

    def _run(self, work: Mapping[str, Any]) -> Any:
        return run_worker(_REA_WORKER, self._runtime.command, self._runtime.env_names,
                          {**work, "expected_version": self._runtime.expected_version}, self._timeout)["answer"]

    def health(self) -> ProviderHealth:
        try:
            return ProviderHealth.model_validate(self._run({"operation": "HEALTH"}))
        except ExtensionError as exc:
            return ProviderHealth(provider_id=self.provider_id, status=ProviderStatus.DEGRADED, code=exc.code)
        except (ValidationError, KeyError):
            return ProviderHealth(provider_id=self.provider_id, status=ProviderStatus.DEGRADED,
                                  code=FailureCode.MALFORMED_RESPONSE.value)

    def discover(self, request: DiscoveryRequest, *, target_path: str) -> DiscoveryOutcome:
        try:
            return DiscoveryOutcome.model_validate(self._run({
                "operation": "DISCOVER", "request": request.model_dump(mode="json"), "target_path": target_path}))
        except ExtensionError as exc:
            failure = FailureCode.TIMEOUT if exc.code == "MCP_TIMEOUT" else FailureCode.PROVIDER_ERROR
        except (ValidationError, KeyError):
            failure = FailureCode.MALFORMED_RESPONSE
        return DiscoveryOutcome(provider_id=self.provider_id, status=ProviderStatus.DEGRADED, failure=failure, evidence=(),
                                limitations=(), capability_supported=False, runtime_version=None, partial=False)


def http_json(method: str, url: str, body: dict[str, Any] | None, timeout: float) -> tuple[int, Any]:
    """The transport of the OpenMAIC adapter: no redirect, no proxy, no compression, a
    bounded body. The adapter normalizes errors."""
    with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
        with client.stream(method, url, json=body, headers=IDENTITY) as response:
            if "content-encoding" in response.headers:
                raise ValueError("RUNTIME_ANSWER_COMPRESSED")
            raw = b""
            for chunk in response.iter_raw():
                raw += chunk
                if len(raw) > MAX_HTTP_BYTES:
                    raise ValueError("RUNTIME_ANSWER_TOO_LARGE")
            return response.status_code, json.loads(raw) if raw else None


def openmaic_provider(runtime: OpenMaicRuntime) -> OpenMaicLearningProvider:
    return OpenMaicLearningProvider(runtime.endpoint, http_json, timeout_seconds=OPENMAIC_SECONDS,
                                    expected_version=runtime.expected_version)


def _authorised(runtime: ReaRuntime | OpenMaicRuntime, project: ProjectFacts) -> None:
    if project.project_id not in runtime.project_ids:
        raise ExtensionError("RUNTIME_NOT_FOR_THIS_PROJECT")
    if project.status != "ACTIVE":
        raise ExtensionError("RUNTIME_PROJECT_NOT_ACTIVE")
    if not runtime.max_classification.permits(project.classification):
        raise ExtensionError("RUNTIME_DATA_LEVEL_TOO_HIGH")


def _reference(project: ProjectFacts) -> str:
    """The project's name inside the loop's records, whose identifiers start with a letter."""
    return f"project-{project.project_id}"


def _scope(project_id: str, work: str, capability: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The work contract and the grant of one operation: one project, one capability, no secret."""
    base = {"work_contract_id": work, "project_id": project_id, "mcp_capabilities": [], "secret_refs": []}
    name = f"CAPABILITY:{capability}"
    return {**base, "required_capabilities": [name], "skill_ids": []}, {**base, "capabilities": [name], "skills": []}


class ExternalRuntimes:
    def __init__(self, directory: Path) -> None:
        self.settings, self._directory = RuntimeStore(directory), Path(directory) / "runtime-work"

    def _store(self) -> LoopStore:
        make_private_directory(self._directory.parent)
        make_private_directory(self._directory)
        return LoopStore(self._directory / "loop.json")

    def health(self, name: RuntimeName) -> ProviderHealth:
        """Starts REA for a moment, or asks OpenMAIC's health address. Only on request."""
        found = self.settings.load()
        try:
            if name == "rea":
                return ContainedRea(rea_ready(found.rea)).health()
            return openmaic_provider(openmaic_ready(found.openmaic)).health()
        except ExtensionError as exc:
            provider = REA_PROVIDER_ID if name == "rea" else OPENMAIC_PROVIDER_ID
            return ProviderHealth(provider_id=provider, status=ProviderStatus.UNAVAILABLE, code=exc.code)

    def inspect(self, project: ProjectFacts, target: Path) -> OperationReceipt:
        """Let REA look at one file the owner named. The receipt holds digests, no content."""
        runtime = rea_ready(self.settings.load().rea)
        _authorised(runtime, project)
        level, path = runtime.max_classification, target.absolute()
        work = f"external-{uuid4().hex}"
        contract, grant = _scope(_reference(project), work, INSPECTION)
        reference = f"target:{canonical_hash(str(path))[:32]}"
        request = DiscoveryRequest(request_id=work, project_id=_reference(project), work_contract_id=work, goal_ref=work,
                                   required_capability=INSPECTION, target_ref=reference,
                                   classification=project.classification)
        service = DiscoveryService(
            ContainedRea(runtime), self._store(), adapter=_adapter(REA_PROVIDER_ID, INSPECTION, "mcp", level),
            capability=_capability(INSPECTION, CapabilityFamily.CODE_INTELLIGENCE, "INSPECT_RUNTIME_CATALOG",
                                   ("target.ref/v1", "discovery.evidence/v1"), Modality.CODE, level))
        registration = TargetRegistration(target_ref=reference, project_id=_reference(project), path=path,
                                          classification=level, owner_authorization_ref=f"terminal:{work}",
                                          allowed_root=path.parent)
        with _closed():
            return service.discover(request, target=registration, contract=contract, grant=grant)

    def _learning(self) -> tuple[LearningService, OpenMaicRuntime]:
        runtime = openmaic_ready(self.settings.load().openmaic)
        level = runtime.max_classification
        store = self._store()
        anchor = self._directory.parent / "runtime-anchor"  # apart from the log it vouches for
        make_private_directory(anchor)
        return LearningService(
            openmaic_provider(runtime), store, adapter=_adapter(OPENMAIC_PROVIDER_ID, LEARNING, "http", level),
            capability=_capability(LEARNING, CapabilityFamily.LEARNING, "RUN_LEARNING_SESSION",
                                   ("learning.goal/v1", "learning.session/v1"), Modality.TEXT, level),
            authority=anchored_session_binding_authority(self._directory / "sessions.jsonl", anchor)), runtime

    def learn(self, project: ProjectFacts, goal: str) -> OperationReceipt:
        """Send a learning goal to OpenMAIC, which chooses its model itself."""
        service, runtime = self._learning()
        _authorised(runtime, project)
        contract, grant = _scope(_reference(project), self._work(project), LEARNING)
        try:
            request = LearningRequest(request_id=f"external-{uuid4().hex}", project_id=_reference(project),
                                      work_contract_id=self._work(project), goal_ref="terminal",
                                      capability_gap_ref="gap:learning", learning_goal=goal)
        except ValidationError:
            raise ExtensionError("RUNTIME_LEARNING_GOAL_INVALID") from None
        with _closed():
            return service.create_session(request, contract=contract, grant=grant, classification=project.classification)

    @staticmethod
    def _work(project: ProjectFacts) -> str:
        """One standing work contract for a project's sessions, so that a later question finds its session."""
        return f"external-learning-{project.project_id}"

    def learning_state(self, project: ProjectFacts, session_ref: str) -> tuple[OperationReceipt, dict[str, Any] | None]:
        service, runtime = self._learning()
        _authorised(runtime, project)
        contract, grant = _scope(_reference(project), self._work(project), LEARNING)
        with _closed():
            receipt = service.session_state(session_ref=session_ref, contract=contract, grant=grant)
            row = self._store().progress().get(session_ref) if receipt.accepted_into_loop else None
        return receipt, row


class _closed:
    """Store and binding errors as closed codes."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind: object, value: BaseException | None, trace: object) -> None:
        if isinstance(value, LoopStoreError | BindingAuthorityError):
            raise ExtensionError("RUNTIME_RECORDS_UNAVAILABLE") from None
