# SPDX-License-Identifier: AGPL-3.0-only
"""The pack: three deterministic, local, in-process capabilities behind Capability Pack V1.

Output is a candidate (``semantic_authority = NONE``). Installing the pack authorizes nothing: a task still needs a
grant and a template, and every run goes through the existing executor.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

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
from pados.packs.files.code import read_diff, read_python
from pados.packs.files.errors import CODES, ReadError
from pados.packs.files.office import read_office

VERSION = "1.0.0"
MAX_INPUT_BYTES = 64 * 1024 * 1024
MAX_OUTPUT_BYTES = 32 * 1024 * 1024
_LICENSE = LicenseInfo(spdx="AGPL-3.0-only")
_CEILING = DataClassification.CONFIDENTIAL  # nothing leaves the process


@dataclass(frozen=True)
class Reader:
    capability_id: str
    name: str  # contract and artifact kind stem
    family: CapabilityFamily
    modality: Modality
    read: Callable[[bytes, str], dict[str, Any]]
    keys: frozenset[str]  # what every result has besides ``schema`` and ``input_sha256``
    description: str

    @property
    def output_contract(self) -> str:
        return f"{self.name}/v1"

    @property
    def checker_id(self) -> str:
        return f"{self.name}.schema"


READERS = (
    Reader("OFFICE_DOCUMENT_READ", "files.office", CapabilityFamily.DOCUMENT_INTELLIGENCE, Modality.TABLE, read_office,
           frozenset({"format", "not_read"}), "Text and cells of docx, pptx, xlsx and csv files"),
    Reader("PYTHON_SYMBOLS", "files.python_symbols", CapabilityFamily.CODE_INTELLIGENCE, Modality.CODE, read_python,
           frozenset({"language", "symbols", "imports", "calls"}), "Definitions, imports and calls of one Python file"),
    Reader("GIT_DIFF_FACTS", "files.git_diff", CapabilityFamily.CODE_INTELLIGENCE, Modality.CODE, read_diff,
           frozenset({"files", "added", "removed"}), "Changed files, line counts and ranges of a Git diff"),
)
CONFIG_DIGEST = canonical_hash({"version": VERSION, "readers": [reader.name for reader in READERS]})


def _capability(reader: Reader) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        capability_id=reader.capability_id, version="1", family=reader.family, operation="READ",
        input_contract=f"{reader.name}.input/v1", output_contract=reader.output_contract,
        determinism=Determinism.DETERMINISTIC, modalities=(reader.modality,), max_classification=_CEILING,
        network_requirement=NetworkRequirement.LOCAL_ONLY,
        verification=(VerificationMethod.SCHEMA, VerificationMethod.DETERMINISTIC_REPLAY),
        failure=FailureSemantics.FAIL_CLOSED, fallback=FallbackPolicy.NONE, lifecycle=LifecycleState.EXPERIMENTAL,
        description=reader.description)


def _descriptor(reader: Reader) -> AdapterDescriptor:
    return AdapterDescriptor(
        adapter_id=reader.name, capability_id=reader.capability_id, version="1", backend="python",
        determinism=Determinism.DETERMINISTIC, max_classification=_CEILING,
        network_requirement=NetworkRequirement.LOCAL_ONLY, license=_LICENSE, lifecycle=LifecycleState.EXPERIMENTAL)


MANIFEST = CapabilityPackManifest(
    pack_id="pados.files", version="1",
    provider=PackProvider(provider_id="pados.files", runtime_id="python", runtime_version=VERSION),
    provenance=PackProvenance(source=PackSource.IN_TREE, license=_LICENSE, publisher="pados"),
    capability_ids=tuple(reader.capability_id for reader in READERS),
    capabilities=tuple(_capability(reader) for reader in READERS), adapters=tuple(_descriptor(reader) for reader in READERS),
    runtime=PackRuntime(runtime_type=RuntimeType.IN_PROCESS, device=(ResourceRequirement(cpu_cores=1),),
                        execution_config_digest=CONFIG_DIGEST, timeout_seconds=120, network=NetworkRequirement.LOCAL_ONLY),
    security=PackSecurity(classification_ceiling=_CEILING, egress=Egress.NONE),
    evidence_requirements=(*CORE_EVIDENCE, "output_contract"),
    verification_hooks=tuple(CheckerSpec(output_contract=reader.output_contract, checker_id=reader.checker_id)
                             for reader in READERS),
    initial_state=CapabilityState.EXPERIMENTAL, failure_codes=tuple(FailureCodeSpec(code=code) for code in CODES))


def _canonical(record: dict[str, Any]) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


class ReaderAdapter:
    def __init__(self, reader: Reader) -> None:
        self._reader, self._descriptor = reader, _descriptor(reader)

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._descriptor

    def available(self) -> bool:
        return True

    def execute(self, request: StageRequest, *, context: StageContext) -> StageOutput:
        if len(request.inputs) != 1:
            raise CapabilityAdapterError("FILES_INPUT_INVALID")
        source = request.inputs[0]
        if source.size_bytes > MAX_INPUT_BYTES:
            raise CapabilityAdapterError("FILES_INPUT_TOO_LARGE")
        try:
            result = self._reader.read(context.artifacts.get(source), source.media_type)
        except ReadError as exc:
            raise CapabilityAdapterError(exc.code) from None
        payload = _canonical({**result, "schema": self._reader.output_contract, "input_sha256": source.sha256})
        if len(payload) > MAX_OUTPUT_BYTES:
            raise CapabilityAdapterError("FILES_OUTPUT_TOO_LARGE")
        ref = context.artifacts.put(payload, media_type="application/json", kind=self._reader.name)
        evidence = {"runtime_version": VERSION, "device": "cpu", "config_digest": CONFIG_DIGEST,
                    "provider_id": MANIFEST.provider.provider_id, "artifact_digest": ref.sha256,
                    "output_contract": self._reader.output_contract}
        return StageOutput(outputs=(ref,), metrics={"bytes": float(source.size_bytes)}, evidence=evidence)


def adapters() -> dict[str, ReaderAdapter]:
    return {reader.name: ReaderAdapter(reader) for reader in READERS}


def checker(reader: Reader) -> Callable[[Sequence[tuple[ArtifactRef, bytes]]], bool]:
    """SCHEMA check: exactly one canonical record of this reader's kind with every required key."""
    def valid(outputs: Sequence[tuple[ArtifactRef, bytes]]) -> bool:
        if len(outputs) != 1 or outputs[0][0].kind != reader.name or len(outputs[0][1]) > MAX_OUTPUT_BYTES:
            return False
        try:
            record = json.loads(outputs[0][1].decode("ascii"))
        except (UnicodeDecodeError, ValueError):
            return False
        return (isinstance(record, dict) and record.get("schema") == reader.output_contract
                and len(str(record.get("input_sha256"))) == 64 and reader.keys <= set(record)
                and _canonical(record) == outputs[0][1])

    return valid
