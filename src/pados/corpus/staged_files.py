# SPDX-License-Identifier: AGPL-3.0-only
"""One staged PDF of a corpus batch, to look at it in the browser before the batch is authorized. Read only."""
from __future__ import annotations

import hashlib

from pados.corpus import operator


def staged_file(project_id: str, batch_id: str, relative_path: str) -> tuple[str, str, bytes]:
    """Name, SHA-256 and bytes of a file that the project's batch recorded; its content must be the recorded one."""
    config = operator.configuration()
    manifest = operator._load_manifest(config, project_id, batch_id)
    entry = next((item for item in manifest.get("files", []) if item.get("relative_path") == relative_path), None)
    if entry is None:
        raise operator.OperatorError("FILE_NOT_FOUND", "the batch has no such file", status_code=404)
    root = operator._batch_root(config, manifest)
    path = root / relative_path
    if path.is_symlink() or not operator._within(path, root) or not path.is_file():
        raise operator.OperatorError("FILE_UNAVAILABLE", "the staged file is not available", status_code=409)
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != str(entry["sha256"]):
        raise operator.OperatorError("STAGING_TREE_CHANGED", "the staged file differs from the batch record", status_code=409)
    return path.name, str(entry["sha256"]), content
