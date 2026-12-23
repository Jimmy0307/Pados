# SPDX-License-Identifier: AGPL-3.0-only
"""The bytes of one recorded artifact, for the artifact viewer and for a download.

The file must be one that the job recorded: same job, same type and, when asked, same SHA-256. It must lie inside the
artifact root, fit the size limit, still have its recorded digest and hold nothing that looks like a secret (such a file
is refused as a whole; a part of it is never sent). The media type comes from a closed list of file endings, never from
the file's content; ``pados.file_response`` sends it so that a browser neither runs nor guesses anything in it.

The handoff given to a worker stays unreadable here, as on the ``content`` route: it is the worker's instruction, not a
result.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.control.product_errors import ProductControlError
from pados.control.work_projection import ARTIFACT_TEXT_TYPES
from pados.execution.context import redact
from pados.memory.security import contains_secret

FILE_MAX_BYTES: Final = 16 * 1024 * 1024
READABLE_TYPES: Final = frozenset(ARTIFACT_TEXT_TYPES)  # a new type is readable only when it is added on purpose
OCTET_STREAM: Final = "application/octet-stream"
MEDIA_TYPES: Final = {
    ".txt": "text/plain; charset=utf-8", ".log": "text/plain; charset=utf-8", ".md": "text/markdown; charset=utf-8",
    ".json": "application/json", ".csv": "text/csv; charset=utf-8", ".pdf": "application/pdf",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
}
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class ArtifactFile:
    name: str
    media_type: str
    sha256: str
    data: bytes


def media_type(name: str) -> str:
    return MEDIA_TYPES.get(Path(name).suffix.lower(), OCTET_STREAM)


def _recorded(session: Session, job_id: str, artifact_type: str, sha256: str | None) -> tuple[Path, str]:
    wanted = (sha256 or "").lower()
    if wanted and not _SHA256.fullmatch(wanted):
        raise ProductControlError("INVALID_IDENTIFIER", 422)
    row = session.execute(
        text("SELECT path, sha256 FROM worker_job_artifacts WHERE job_id = CAST(:id AS uuid) "
             "AND artifact_type = :type AND (:sha256 = '' OR lower(sha256) = :sha256) "
             "ORDER BY created_at DESC, id DESC LIMIT 1"),
        {"id": job_id, "type": artifact_type, "sha256": wanted},
    ).mappings().first()
    if row is None:
        raise ProductControlError("ARTIFACT_NOT_FOUND", 404)
    return Path(str(row["path"])).resolve(), str(row["sha256"]).lower()


def _bounded(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            data = handle.read(FILE_MAX_BYTES + 1)
    except OSError as exc:
        raise ProductControlError("ARTIFACT_UNAVAILABLE", 409) from exc
    if len(data) > FILE_MAX_BYTES:
        raise ProductControlError("ARTIFACT_TOO_LARGE", 413)
    return data


def read_artifact_file(session: Session, artifact_root: Path, job_id: str, artifact_type: str,
                       sha256: str | None = None) -> ArtifactFile:
    if artifact_type not in READABLE_TYPES:
        raise ProductControlError("ARTIFACT_TYPE_NOT_READABLE", 422)
    path, recorded = _recorded(session, job_id, artifact_type, sha256)
    if artifact_root.resolve() not in path.parents:
        raise ProductControlError("ARTIFACT_PATH_OUTSIDE_ROOT", 403)
    data = _bounded(path)
    if hashlib.sha256(data).hexdigest() != recorded:
        raise ProductControlError("ARTIFACT_INTEGRITY_MISMATCH", 409)
    content = data.decode("utf-8", errors="replace")
    if contains_secret(content) or redact(content) != content:  # the second one knows bare provider tokens
        raise ProductControlError("ARTIFACT_CONTAINS_SECRET", 409)
    return ArtifactFile(path.name, media_type(path.name), recorded, data)
