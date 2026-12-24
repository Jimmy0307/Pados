# SPDX-License-Identifier: AGPL-3.0-only
"""The form of a job's record as a device sends it, checked once, where it arrives.

The MAC proves who wrote a record, not that it is well-formed. Everything behind this check reads the fields without
looking at their types again. Fields that are not named here are kept and covered by the MAC.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from pados.compute_node.failures import NodeExecutionError


class _Artifact(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)

    artifact_id: str
    path: str
    sha256: str
    size_bytes: int
    media_type: str


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)

    job_id: str
    state: str
    node_id: str | None = None
    request_id: str | None = None
    work_package_id: str | None = None
    run_id: str | None = None
    capability: str | None = None
    model_id: str | None = None
    classification: str | None = None
    input_sha256: str | None = None
    input_items: int | None = None
    output_path: str | None = None
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    queue_delay_ms: float | None = None
    inference_ms: float | None = None
    error_code: str | None = None
    error_detail: dict[str, Any] | None = None
    execution: dict[str, Any] | None = None
    artifacts: list[_Artifact] | None = None
    runtime: dict[str, Any] | None = None
    manifest_hash: str | None = None
    node_runtime_version: str | None = None
    record_mac: str | None = None


def checked_record(record: dict[str, Any]) -> dict[str, Any]:
    """The same record, or ``NODE_RECEIPT_INVALID``. Nothing of a refused one is repeated."""
    try:
        _Record.model_validate(record)
    except ValidationError:
        raise NodeExecutionError("NODE_RECEIPT_INVALID") from None
    return record
