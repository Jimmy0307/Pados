# SPDX-License-Identifier: AGPL-3.0-only
"""The pack: one deterministic, local capability that reads a DXF drawing, behind Capability Pack V1.

The file is parsed in the contained process that also reads imported documents, never in the caller's process. Output is a
candidate (``semantic_authority = NONE``) and installing the pack authorizes nothing.
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Final

from pados.capability.adapter import CapabilityAdapterError, StageContext, StageOutput, StageRequest
from pados.capability.artifacts import ArtifactRef
from pados.capability.model import (
    AdapterDescriptor,
    CapabilityDescriptor,
    CapabilityFamily,
    Determinism,
    FailureSemantics,
    FallbackPolicy,
    LicenseInfo,
    LifecycleState,
    Modality,
    ResourceRequirement,
    VerificationMethod,
)
from pados.capability.pack import (
    CORE_EVIDENCE,
    CapabilityPackManifest,
    CheckerSpec,
    Egress,
    FailureCodeSpec,
    PackProvenance,
    PackProvider,
    PackRuntime,
    PackSecurity,
    PackSource,
    RuntimeType,
)
from pados.capability_loop.contracts import CapabilityState
from pados.connectivity.requirements import NetworkRequirement
from pados.enterprise.classification import DataClassification
from pados.execution.context import canonical_hash
from pados.packs.drawings.errors import CODES
from pados.packs.drawings.facts import MAX_BYTES
from pados.project_knowledge.errors import KnowledgeError
from pados.project_knowledge.extraction import BUDGET, extract
from pados.project_knowledge.formats import format_of
from pados.project_knowledge.tools import OcrSettings

VERSION: Final = "1.0.0"
NAME: Final = "drawings.dxf"
CONTRACT: Final = f"{NAME}/v1"
CAPABILITY: Final = "DRAWING_READ"
MAX_OUTPUT_BYTES: Final = 32 * 1024 * 1024
TIMEOUT, UNAVAILABLE = "DRAWING_READ_TIMEOUT", "DRAWING_READER_UNAVAILABLE"
_CODES = {"KNOWLEDGE_FILE_MALFORMED": "DRAWING_DAMAGED", "KNOWLEDGE_NO_TEXT": "DRAWING_DAMAGED", "KNOWLEDGE_EXPANSION_LIMIT": "DRAWING_TOO_LARGE",
          "KNOWLEDGE_DRAWING_TOO_COMPLEX": "DRAWING_TOO_COMPLEX", "KNOWLEDGE_PARSE_RESOURCE_LIMIT": "DRAWING_TOO_COMPLEX",
          "KNOWLEDGE_CONTENT_MISMATCH": "DRAWING_FORMAT_NOT_READ", "KNOWLEDGE_PARSE_TIMEOUT": TIMEOUT}
_LICENSE = LicenseInfo(spdx="AGPL-3.0-only")
_CEILING = DataClassification.CONFIDENTIAL  # nothing leaves the computer
CONFIG_DIGEST = canonical_hash({"version": VERSION, "max_bytes": MAX_BYTES, "wall_seconds": BUDGET.wall_seconds})

_CAPABILITY = CapabilityDescriptor(
    capability_id=CAPABILITY, version="1", family=CapabilityFamily.DOCUMENT_INTELLIGENCE, operation="READ",
    input_contract=f"{NAME}.input/v1", output_contract=CONTRACT, determinism=Determinism.DETERMINISTIC,
    modalities=(Modality.STRUCTURED,), max_classification=_CEILING, network_requirement=NetworkRequirement.LOCAL_ONLY,
    verification=(VerificationMethod.SCHEMA, VerificationMethod.DETERMINISTIC_REPLAY), failure=FailureSemantics.FAIL_CLOSED,
    fallback=FallbackPolicy.NONE, lifecycle=LifecycleState.EXPERIMENTAL,
    description="Layers, blocks, texts, dimensions, units and extents of a DXF drawing")
_DESCRIPTOR = AdapterDescriptor(
    adapter_id=NAME, capability_id=CAPABILITY, version="1", backend="python", determinism=Determinism.DETERMINISTIC,
    max_classification=_CEILING, network_requirement=NetworkRequirement.LOCAL_ONLY, license=_LICENSE,
    lifecycle=LifecycleState.EXPERIMENTAL)
MANIFEST = CapabilityPackManifest(
    pack_id="pados.drawings", version="1",
    provider=PackProvider(provider_id="pados.drawings", runtime_id="python", runtime_version=VERSION),
    provenance=PackProvenance(source=PackSource.IN_TREE, license=_LICENSE, publisher="pados"),
    capability_ids=(CAPABILITY,), capabilities=(_CAPABILITY,), adapters=(_DESCRIPTOR,),
    runtime=PackRuntime(runtime_type=RuntimeType.LOCAL_SUBPROCESS, device=(ResourceRequirement(cpu_cores=1),),
                        execution_config_digest=CONFIG_DIGEST, timeout_seconds=120, network=NetworkRequirement.LOCAL_ONLY),
    security=PackSecurity(classification_ceiling=_CEILING, egress=Egress.NONE),
    evidence_requirements=(*CORE_EVIDENCE, "output_contract"),
    verification_hooks=(CheckerSpec(output_contract=CONTRACT, checker_id=f"{NAME}.schema"),),
    initial_state=CapabilityState.EXPERIMENTAL,
    failure_codes=(*(FailureCodeSpec(code=code) for code in CODES),
                   *(FailureCodeSpec(code=code, retryable=True) for code in (TIMEOUT, UNAVAILABLE))))


def _canonical(record: dict[str, Any]) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


class DrawingAdapter:
    @property
    def descriptor(self) -> AdapterDescriptor:
        return _DESCRIPTOR

    def available(self) -> bool:
        return True

    def execute(self, request: StageRequest, *, context: StageContext) -> StageOutput:
        if len(request.inputs) != 1:
            raise CapabilityAdapterError("DRAWING_INPUT_INVALID")
        source = request.inputs[0]
        if source.size_bytes > MAX_BYTES:
            raise CapabilityAdapterError("DRAWING_TOO_LARGE")
        try:
            found = extract(format_of("drawing.dxf"), context.artifacts.get(source), OcrSettings())
        except KnowledgeError as exc:
            raise CapabilityAdapterError(_CODES.get(exc.code, UNAVAILABLE)) from None
        payload = _canonical({
            "schema": CONTRACT, "input_sha256": source.sha256, "warnings": list(found.warnings),
            "passages": [{"anchor": unit.anchor, "text": unit.text, "source": unit.source} for unit in found.units]})
        if len(payload) > MAX_OUTPUT_BYTES:
            raise CapabilityAdapterError("DRAWING_TOO_LARGE")
        ref = context.artifacts.put(payload, media_type="application/json", kind=NAME)
        return StageOutput(outputs=(ref,), metrics={"bytes": float(source.size_bytes)}, evidence={
            "runtime_version": VERSION, "device": "cpu", "config_digest": CONFIG_DIGEST,
            "provider_id": MANIFEST.provider.provider_id, "artifact_digest": ref.sha256, "output_contract": CONTRACT})


def valid(outputs: Sequence[tuple[ArtifactRef, bytes]]) -> bool:
    """SCHEMA check: exactly one canonical record with every required key."""
    if len(outputs) != 1 or outputs[0][0].kind != NAME or len(outputs[0][1]) > MAX_OUTPUT_BYTES:
        return False
    try:
        record = json.loads(outputs[0][1].decode("ascii"))
    except (UnicodeDecodeError, ValueError):
        return False
    return (isinstance(record, dict) and record.get("schema") == CONTRACT and len(str(record.get("input_sha256"))) == 64
            and isinstance(record.get("warnings"), list) and bool(record.get("passages")) and _canonical(record) == outputs[0][1])
