# SPDX-License-Identifier: AGPL-3.0-only
"""The files a job made (``pados.worker.step_inputs``): the list with digests, and one file, checked before it leaves."""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from sqlalchemy.orm import Session

from pados.control.product_errors import require_uuid
from pados.memory.security import contains_secret
from pados.work_kinds.contract import OUTPUT_MAX_BYTES
from pados.work_management.common import WorkRefused, rows
from pados.worker.step_inputs import OUTPUT_PREFIX

# Served as what the browser saves and never opens as a page.
_MEDIA: Mapping[str, str] = MappingProxyType({".md": "text/markdown; charset=utf-8", ".csv": "text/csv; charset=utf-8",
                                              ".json": "application/json", ".txt": "text/plain; charset=utf-8",
                                              ".svg": "image/svg+xml", **{
    f".{name}": f"application/vnd.openxmlformats-officedocument.{kind}" for name, kind in (
        ("docx", "wordprocessingml.document"), ("xlsx", "spreadsheetml.sheet"), ("pptx", "presentationml.presentation"))}})
_FILES = """
    SELECT DISTINCT ON (artifact_type) artifact_type, path, lower(sha256) AS sha256, created_at
    FROM worker_job_artifacts WHERE job_id = CAST(:job AS uuid) AND artifact_type LIKE 'output:%'
    ORDER BY artifact_type, created_at DESC, id DESC"""


@dataclass(frozen=True)
class OutputContent:
    name: str
    media_type: str
    sha256: str
    data: bytes


def _found(session: Session, job_id: str) -> dict[str, dict[str, Any]]:
    return {str(row["artifact_type"]).removeprefix(OUTPUT_PREFIX): row
            for row in rows(session, _FILES, {"job": require_uuid(job_id)})}


def list_outputs(session: Session, job_id: str) -> list[dict[str, Any]]:
    return [{"name": name, "sha256": row["sha256"], "created_at": row["created_at"]}
            for name, row in _found(session, job_id).items()]


def read_output(session: Session, root: Path, job_id: str, name: str) -> OutputContent:
    row = _found(session, job_id).get(name)
    if row is None:
        raise WorkRefused("OUTPUT_NOT_FOUND", 404)
    path = Path(str(row["path"])).resolve()
    if root.resolve() not in path.parents:
        raise WorkRefused("ARTIFACT_PATH_OUTSIDE_ROOT", 403)
    try:
        if path.stat().st_size > OUTPUT_MAX_BYTES:
            raise WorkRefused("ARTIFACT_TOO_LARGE", 413)
        data = path.read_bytes()
    except OSError as exc:
        raise WorkRefused("ARTIFACT_UNAVAILABLE") from exc
    if hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise WorkRefused("ARTIFACT_INTEGRITY_MISMATCH")
    if contains_secret(data.decode("utf-8", errors="replace")):
        raise WorkRefused("ARTIFACT_LOOKS_LIKE_IT_HOLDS_A_KEY")
    return OutputContent(name, _MEDIA.get(path.suffix, "application/octet-stream"), str(row["sha256"]), data)
