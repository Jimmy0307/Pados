# SPDX-License-Identifier: AGPL-3.0-only
"""One approved MCP tool as one capability of the existing fabric: descriptor, adapter, grant, decision, execution.

Nothing is registered for good. For each run the registry gets exactly the one tool that the approved step names. The
grant and the human decision are read from the control approval at that moment, so a withdrawal counts until the call.
The result is a candidate from a stranger; the check says that it is well formed, not that it is right.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pados.capability.adapter import CapabilityAdapterError, StageContext, StageOutput, StageRequest
from pados.capability.artifacts import ArtifactRef, ObjectStoreArtifacts
from pados.capability.decision_ledger import FileConsumedDecisionLedger
from pados.capability.executor import CapabilityExecutor, ExecutionResult
from pados.capability.graph import DecompositionTemplate, TemplateRegistry
from pados.capability.human_decision import HumanDecisionRefused, VerifiedHumanDecision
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
from pados.capability.planner import CapabilityPlanner
from pados.capability.provenance import InMemoryInputProvenance
from pados.capability.registry import CapabilityRegistry
from pados.capability.task import TaskContract, TaskInput
from pados.capability.verification import ValidatorRegistry, VerificationEngine
from pados.connectivity.requirements import NetworkRequirement
from pados.execution.context import canonical_hash
from pados.extensions.json_schema import problems
from pados.extensions.store import ExtensionError
from pados.mcp_gateway.model import McpServerEntry, PinnedTool
from pados.mcp_gateway.step import McpPlanStep

INPUT_CONTRACT = "mcp.tool_arguments/v1"
OUTPUT_CONTRACT = "mcp.tool_result/v1"
RESULT_SCHEMA = "pados.mcp.tool-result.v1"
RESULT_KIND = "mcp.tool_result"
ARGUMENTS_KIND = "mcp.tool_arguments"
JSON_TYPE = "application/json"
TASK_TYPE = "mcp.tool_call"
OPERATOR = "operator.mcp"
_PARAMETERS = ("server_id", "tool_digest", "server_digest")

Call = Callable[[McpServerEntry, PinnedTool, Mapping[str, Any], float], dict[str, Any]]
Authorised = Callable[[], None]  # raises ExtensionError when the approval does not hold at this moment


def capability_id(server_id: str, tool: str) -> str:
    """Readable, and different for every server and tool: a changed name can never take over another one's grant."""
    words = re.sub(r"[^A-Z0-9]+", "_", f"{server_id}_{tool}".upper()).strip("_")[:44]
    return f"MCP_{words}_{canonical_hash([server_id, tool])[:8].upper()}"


def descriptors(entry: McpServerEntry, tool: PinnedTool) -> tuple[CapabilityDescriptor, AdapterDescriptor]:
    identity = capability_id(entry.server_id, tool.name)
    capability = CapabilityDescriptor(
        capability_id=identity, version=tool.digest[:12], family=CapabilityFamily.EXECUTION, operation="CALL_MCP_TOOL",
        input_contract=INPUT_CONTRACT, output_contract=OUTPUT_CONTRACT, determinism=Determinism.PROBABILISTIC,
        modalities=(Modality.STRUCTURED, Modality.TEXT), max_classification=entry.max_classification,
        network_requirement=NetworkRequirement.WAN_REQUIRED,  # nothing keeps a server from using the network
        verification=(VerificationMethod.SCHEMA, VerificationMethod.HUMAN_REVIEW), lifecycle=LifecycleState.EXPERIMENTAL,
        description="Tool of a registered MCP server")
    adapter = AdapterDescriptor(
        adapter_id=f"mcp.{identity.lower()}", capability_id=identity, version=tool.digest[:12], backend="mcp",
        determinism=Determinism.PROBABILISTIC, max_classification=entry.max_classification,
        network_requirement=NetworkRequirement.WAN_REQUIRED, lifecycle=LifecycleState.EXPERIMENTAL,
        license=LicenseInfo(spdx="LicenseRef-Unknown", distribution=Distribution.EXTERNAL_SERVICE if entry.url
                            else Distribution.RUNTIME_OPTIONAL))
    return capability, adapter


def canonical(document: Mapping[str, Any]) -> bytes:
    return json.dumps(document, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii")


class McpToolAdapter:
    def __init__(self, entry: McpServerEntry, tool: PinnedTool, descriptor: AdapterDescriptor, call: Call,
                 timeout_seconds: float) -> None:
        self._entry, self._tool, self._descriptor = entry, tool, descriptor
        self._call = call
        self._timeout = timeout_seconds
        self.reported: str | None = None  # what the tool said when it reported an error itself

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._descriptor

    def available(self) -> bool:
        return True  # the call itself finds out; a probe would start the server once more

    def execute(self, request: StageRequest, *, context: StageContext) -> StageOutput:
        arguments = json.loads(context.artifacts.get(request.inputs[0]))
        started = time.monotonic()
        try:
            result = self._call(self._entry, self._tool, arguments, self._timeout)
        except ExtensionError as exc:
            raise CapabilityAdapterError(exc.code) from None
        if result["is_error"]:
            texts = [item["text"] for item in result["content"] if item["type"] == "text"]
            self.reported = "\n".join(texts)[:2000]
            raise CapabilityAdapterError("MCP_TOOL_REPORTED_ERROR")
        schema = self._tool.output_schema
        if schema is not None and problems(schema, result["structured"]):
            raise CapabilityAdapterError("MCP_RESULT_DOES_NOT_FIT_ITS_SCHEMA")
        record = {"schema": RESULT_SCHEMA, "server_id": self._entry.server_id, "tool": self._tool.name,
                  "tool_digest": self._tool.digest, "untrusted": True, "output_schema_checked": schema is not None,
                  "content": result["content"], "structured": result["structured"]}
        ref = context.artifacts.put(canonical(record), media_type=JSON_TYPE, kind=RESULT_KIND)
        return StageOutput(outputs=(ref,), metrics={"milliseconds": (time.monotonic() - started) * 1000.0},
                           evidence={"provider_id": f"mcp.{self._entry.server_id}", "artifact_digest": ref.sha256,
                                     "config_digest": self._entry.digest, "tool_digest": self._tool.digest,
                                     "runtime_version": self._entry.reported.get("version", "")[:40] or "unknown",
                                     "input_digest": request.inputs[0].sha256})


def result_valid(outputs: Sequence[tuple[ArtifactRef, bytes]]) -> bool:
    if len(outputs) != 1 or outputs[0][0].kind != RESULT_KIND:
        return False
    try:
        record = json.loads(outputs[0][1])
    except ValueError:
        return False
    return (isinstance(record, dict) and record.get("schema") == RESULT_SCHEMA and record.get("untrusted") is True
            and isinstance(record.get("content"), list) and canonical(record) == outputs[0][1])


@dataclass(frozen=True)
class ApprovalGrant:
    """``GrantSource``: the one capability of the step, for as long as its approval holds."""

    step: McpPlanStep
    capability: str
    authorised: Authorised

    def current_grant(self, *, project_id: str, work_contract_id: str) -> Mapping[str, Any]:
        if project_id != self.step.project_id or work_contract_id != self.step.step_id:
            raise LookupError("GRANT_NOT_FOUND")
        try:
            self.authorised()
        except ExtensionError:
            raise LookupError("GRANT_NOT_FOUND") from None
        return {"work_contract_id": work_contract_id, "project_id": project_id,
                "capabilities": [f"CAPABILITY:{self.capability}"]}


class ApprovalDecision:
    """``HumanDecisionVerifier`` over the control approval a person gave in PADOS: checked again, then used up."""

    def __init__(self, step: McpPlanStep, approval_id: str, authorised: Authorised,
                 used: FileConsumedDecisionLedger) -> None:
        self._step, self._approval_id = step, approval_id
        self._authorised, self._used = authorised, used

    @property
    def durable_single_use(self) -> bool:
        return self._used.durable

    def verify_and_consume(self, record: Mapping[str, Any], *, task_id: str, plan_hash: str,
                           now: datetime) -> VerifiedHumanDecision:
        expected = {"approval_id": self._approval_id, "step_digest": self._step.digest}
        if dict(record) != expected or task_id != self._step.task_id:
            raise HumanDecisionRefused("MCP_STEP_APPROVAL_MISMATCH")
        try:
            self._authorised()
        except ExtensionError as exc:
            raise HumanDecisionRefused(exc.code) from None
        reference = self._approval_id.replace("-", "")
        self._used.consume(reference)
        return VerifiedHumanDecision(decision_ref=reference, task_id=task_id, plan_hash=plan_hash,
                                     operator="operator.control", expires_at=now.isoformat())


def _template(capability: str) -> DecompositionTemplate:
    return DecompositionTemplate.model_validate({
        "template_id": "mcp.tool_call", "version": "1", "task_type": TASK_TYPE,
        "graph": {"stages": [{"stage_id": "call", "capability_id": capability, "parameters": {},
                              "inputs": [{"source": "TASK_INPUT", "name": "arguments"}],
                              "task_parameters": list(_PARAMETERS)}]}})


@dataclass(frozen=True)
class StepRun:
    result: ExecutionResult
    output: ArtifactRef | None
    reported: str | None
    receipt: ArtifactRef


def _keep_receipt(result: ExecutionResult, directory: Path) -> ArtifactRef:
    """The fabric's receipt, stored by its digest. The step's audit entry in the database names that digest; the
    executor's own ledger stays with the operator who runs an executor (only the executor may name its writer)."""
    raw = canonical({"schema": "pados.mcp.step-receipt.v1", "receipt": result.plan_receipt.model_dump(mode="json")})
    return ObjectStoreArtifacts(directory / "objects").put(raw, media_type=JSON_TYPE, kind="mcp.step_receipt")


def execute_step(step: McpPlanStep, approval_id: str, entry: McpServerEntry, tool: PinnedTool, *, arguments: ArtifactRef,
                 directory: Path, authorised: Authorised, call: Call) -> StepRun:
    """Plan and execute the step through the fabric. ``approval_id`` is used up before the server is contacted."""
    capability, descriptor = descriptors(entry, tool)
    adapter = McpToolAdapter(entry, tool, descriptor, call, step.timeout_seconds)
    registry = CapabilityRegistry()
    registry.register_capability(capability, operator=OPERATOR)
    registry.install(adapter, operator=OPERATOR)
    registry.register_adapter(descriptor.adapter_id, capability_id=capability.capability_id, operator=OPERATOR)
    templates, schemas = TemplateRegistry(), ValidatorRegistry()
    templates.register(_template(capability.capability_id))
    schemas.register(OUTPUT_CONTRACT, "mcp.tool_result.schema", result_valid)
    grants = ApprovalGrant(step, capability.capability_id, authorised)
    provenance = InMemoryInputProvenance({arguments.sha256: (step.project_id, step.classification)})
    task = TaskContract(
        task_id=step.task_id, task_type=TASK_TYPE, project_id=step.project_id, work_contract_id=step.step_id,
        classification=step.classification, network_policy=NetworkRequirement.WAN_REQUIRED, human_gate=True,
        required_outputs=(OUTPUT_CONTRACT,), parameters={"server_id": entry.server_id, "tool_digest": tool.digest,
                                                         "server_digest": entry.digest},
        inputs=(TaskInput(name="arguments", ref=arguments, project_id=step.project_id,
                          classification=step.classification),))
    plan = CapabilityPlanner(registry, templates, grants, provenance=provenance).plan(task)
    if not plan.feasible:
        raise ExtensionError("MCP_STEP_NOT_FEASIBLE")
    used = FileConsumedDecisionLedger(directory / "mcp-approvals-used.jsonl")
    executor = CapabilityExecutor(
        registry, ObjectStoreArtifacts(directory / "objects"), grants, templates=templates, provenance=provenance,
        human_decisions=ApprovalDecision(step, approval_id, authorised, used), verifier=VerificationEngine(schemas=schemas),
        max_outputs=1)
    result = executor.execute(plan, task, human_decision={"approval_id": approval_id, "step_digest": step.digest})
    produced = result.outputs.get("call", ())
    return StepRun(result, produced[0] if produced else None, adapter.reported, _keep_receipt(result, directory))
