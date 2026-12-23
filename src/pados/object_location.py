# SPDX-License-Identifier: AGPL-3.0-only
"""Where the file of a content-addressed object lies now. Reads no content and decides nothing about it."""
from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath

_DIGEST = re.compile(r"[0-9a-f]{64}")


def located(root: Path, storage_uri: str, content_hash: str) -> Path | None:
    """The file of a recorded object below ``root``, or ``None``.

    A record is immutable, so after a restore to another folder or computer it still names the old place. An object is
    named by its content: such a file is looked for under the same name in this store, and nowhere else. The caller
    compares the content with the recorded hash in either case."""
    recorded = Path(storage_uri).resolve()
    if recorded.is_relative_to(root):
        return recorded
    digest = content_hash.removeprefix("sha256:")
    name = (digest[:2], digest[2:4], digest)
    if not _DIGEST.fullmatch(digest) or PureWindowsPath(storage_uri).parts[-3:] != name:
        return None
    target = root.joinpath(*name).resolve()
    return target if target.is_relative_to(root) and target.is_file() else None
