# SPDX-License-Identifier: AGPL-3.0-only
"""Names and places of the notes: portable file names, and never a path outside the PADOS folder of the vault."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath

from pados.control.product_errors import ProductControlError
from pados.vault.notes import Record

ROOT = "PADOS"  # everything PADOS writes is inside this folder of the vault
MANIFEST = ".pados-export.json"
INBOX = "Inbox"
_NAME_MAX = 60
_UNSAFE = re.compile(r"""[\\/:*?"<>|#^\[\]%`.]""")


def safe_name(title: str, fallback: str) -> str:
    """A title as part of a file name on Windows, macOS and Linux, and inside a wikilink."""
    kept = "".join(" " if unicodedata.category(ch)[0] in "CZ" else ch for ch in unicodedata.normalize("NFC", title))
    return " ".join(_UNSAFE.sub(" ", kept).split())[:_NAME_MAX].strip() or fallback


def folder_name(project_name: str, project_id: str) -> str:
    return f"{safe_name(project_name, 'Project')} {project_id[:8]}"


def note_path(record: Record, project_folder: str) -> str:
    identity = record.key.partition(":")[2]
    name = safe_name(record.title, record.kind) + (f" {identity[:8]}" if record.folder else "")
    return "/".join(part for part in (ROOT, project_folder, record.folder, f"{name}.md") if part)


def assign_paths(records: Iterable[Record], project_folder: str, known: Mapping[str, str]) -> dict[str, str]:
    """A note keeps the path of its first export, so links a person made stay good when a title changes."""
    chosen: dict[str, str] = {}
    used = {path.casefold() for path in known.values()}
    for record in records:
        path = known.get(record.key)
        if path is None:
            path = note_path(record, project_folder)
            if path.casefold() in used:
                path = f"{path.removesuffix('.md')} {record.key.partition(':')[2]}.md"
            used.add(path.casefold())
        chosen[record.key] = path
    return chosen


def is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def vault_root(configured: str) -> Path:
    """The folder the operator configured. It must exist: a typing mistake must not make a new folder."""
    if not configured.strip():
        raise ProductControlError("VAULT_NOT_CONFIGURED", 409)
    path = Path(configured).expanduser()
    if not path.is_absolute():
        raise ProductControlError("VAULT_PATH_NOT_ABSOLUTE", 409)
    try:
        root = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ProductControlError("VAULT_NOT_FOUND", 409) from exc
    if not root.is_dir():
        raise ProductControlError("VAULT_NOT_FOUND", 409)
    return root


def inside(root: Path, relative: str) -> Path:
    """A path below ``root`` without ``..``, links or junctions on the way."""
    parts = PurePosixPath(relative).parts
    if not parts or parts[0] != ROOT or "\\" in relative or ":" in relative or "\x00" in relative or ".." in parts:
        raise ProductControlError("VAULT_PATH_REFUSED", 409)
    current = root
    for part in parts:
        current = current / part
        if is_link(current):
            raise ProductControlError("VAULT_LINK_REFUSED", 409)
    if root not in current.resolve().parents:
        raise ProductControlError("VAULT_PATH_REFUSED", 409)
    return current
