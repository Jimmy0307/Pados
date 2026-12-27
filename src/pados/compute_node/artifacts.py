# SPDX-License-Identifier: AGPL-3.0-only
"""Node-local immutable, content-addressed artifact store. Nothing stays long: see ``jobs.JobManager``."""
from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from pados.identity import fs_security


@dataclass(frozen=True)
class ArtifactRef:
    artifact_id: str
    sha256: str
    size_bytes: int
    media_type: str
    path: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class ArtifactIntegrityError(RuntimeError):
    pass


def private_directory(path: Path) -> Path:
    """``path`` as a folder that only this account can open; one that others can open is refused with a code."""
    if not path.exists():
        fs_security.make_private_directory(path)
    elif os.name != "nt":
        with contextlib.suppress(PermissionError):  # not ours: the check below refuses it
            path.chmod(0o700)
    try:
        reason = fs_security.problem(path)
    except (OSError, fs_security.StoreInsecure):
        reason = "unreadable"
    if reason is not None:
        raise PermissionError("NODE_STATE_NOT_PRIVATE")
    return path


class ArtifactStore:
    def __init__(self, root: Path) -> None:
        self.root = private_directory(root.resolve())
        self._changing = threading.Lock()  # an old answer that is stored again must not go in the same moment

    def put(self, payload: bytes, *, media_type: str, path: str) -> ArtifactRef:
        digest = hashlib.sha256(payload).hexdigest()
        with self._changing:
            self._keep(payload, digest)
        return ArtifactRef(artifact_id=f"sha256:{digest}", sha256=digest, size_bytes=len(payload),
                           media_type=media_type, path=path)

    def _keep(self, payload: bytes, digest: str) -> None:
        target = self.root / digest
        if target.is_file():  # the same bytes again: the file stays and its age starts anew
            target.chmod(0o600)
            os.utime(target)
            target.chmod(0o400)
            return
        tmp = self.root / f".{digest}.{secrets.token_hex(6)}.tmp"
        with os.fdopen(fs_security.create_private_file(tmp), "wb") as stream:
            stream.write(payload)
        os.chmod(tmp, 0o400)
        os.replace(tmp, target)

    def get(self, artifact_id: str) -> bytes:
        digest = artifact_id.removeprefix("sha256:")
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise KeyError("ARTIFACT_ID_INVALID")
        target = self.root / digest
        if not target.is_file():
            raise KeyError("ARTIFACT_NOT_FOUND")
        payload = target.read_bytes()
        if hashlib.sha256(payload).hexdigest() != digest:
            raise ArtifactIntegrityError("ARTIFACT_INTEGRITY_FAILED")
        return payload

    def delete(self, digest: str) -> None:
        self._unlink(self.root / digest)

    def delete_older_than(self, seconds: float) -> int:
        """Also what an earlier run of the node left behind."""
        limit = time.time() - seconds
        return sum(self._delete_if_old(path, limit) for path in list(self.root.iterdir()))

    def _delete_if_old(self, path: Path, limit: float) -> bool:
        with self._changing:
            old = path.is_file() and path.stat().st_mtime < limit
            if old:
                self._unlink(path)
        return old

    @staticmethod
    def _unlink(path: Path) -> None:
        with contextlib.suppress(FileNotFoundError):
            path.chmod(0o600)  # Windows deletes no read-only file
            path.unlink()
