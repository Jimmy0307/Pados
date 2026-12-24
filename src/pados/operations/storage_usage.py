# SPDX-License-Identifier: AGPL-3.0-only
"""Where the space goes: per project against its budget, equal files, and the model caches. Everything here only reads.

* A project's bytes are its documents (when its folder is under the approved workspace root) and its job evidence. A
  project whose folder is elsewhere is reported without a document size: that folder is the owner's, not PADOS's.
* Equal files are found by size and then SHA-256, inside PADOS's own artifact and log directories, within a bound. They
  are reported and never removed: two receipts may be equal and both be evidence.
* Model files belong to the runtime that downloaded them. PADOS measures them and never deletes them.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.config import Settings, artifact_root
from pados.lifecycle.fswalk import FsPolicyError, WalkStats, walk_files
from pados.lifecycle.storage_flexibility import StorageBudget
from pados.project_knowledge.tools import ToolError, load_tools

_WARN_FRACTION = 0.85
_MAX_PROJECTS = 200
_MAX_JOBS = 20_000
_MAX_FILES = 50_000
_MAX_HASHED_BYTES = 512 * 1024 * 1024
_MAX_GROUPS = 50
_MAX_TAGS_BYTES = 1024 * 1024
_CATALOG = "PADOS_MODEL_ROOT"


def _measure(root: Path) -> dict[str, Any]:
    """Bytes and files below ``root``; links are not followed."""
    stats, total, count = WalkStats(max_entries=_MAX_FILES), 0, 0
    try:
        for entry in walk_files(root, max_entries=_MAX_FILES, stats=stats):
            total, count = total + entry.size_bytes, count + 1
    except (FsPolicyError, OSError):
        return {"status": "UNREADABLE", "bytes": None, "files": None}
    return {"status": "PARTIAL" if stats.truncated else "MEASURED" if root.exists() else "MISSING",
            "bytes": total, "files": count}


def _budget_state(used: int | None, budget: int | None) -> str:
    if budget is None:
        return "NO_BUDGET"
    if used is None:
        return "UNKNOWN"
    return "OVER_BUDGET" if used > budget else "NEAR_BUDGET" if used >= budget * _WARN_FRACTION else "WITHIN_BUDGET"


def _documents(root_path: str, workspace: Path | None) -> int | None:
    if workspace is None or not root_path:
        return None
    folder = Path(root_path)
    try:
        if folder.is_symlink() or workspace not in folder.resolve().parents:
            return None
    except OSError:
        return None
    measured: int | None = _measure(folder)["bytes"]
    return measured


def _workspace(settings: Settings) -> Path | None:
    configured = str(settings.product_workspace_root or "")
    return Path(configured).expanduser().resolve() if configured else None


def project_bytes(session: Session, settings: Settings, project_id: str) -> int:
    """Documents in the project's folder and job evidence of one project: what its budget already carries."""
    root = session.execute(text("SELECT root_path FROM projects WHERE id = CAST(:p AS uuid)"), {"p": project_id}).scalar()
    jobs = session.execute(text("SELECT id::text FROM worker_jobs WHERE project_id = CAST(:p AS uuid) LIMIT :n"),
                           {"p": project_id, "n": _MAX_JOBS}).scalars()
    folder = artifact_root(settings) / "worker_jobs"
    evidence = sum(_measure(folder / str(job))["bytes"] or 0 for job in jobs if (folder / str(job)).is_dir())
    return evidence + (_documents(str(root or ""), _workspace(settings)) or 0)


def project_usage(session: Session, settings: Settings, budget: StorageBudget,
                  originals: Mapping[str, int] | None = None) -> dict[str, Any]:
    """``originals``: what each project keeps of its imported files (corpus database); None when that is unknown."""
    projects = session.execute(text("SELECT id::text, name, root_path FROM projects ORDER BY name, id LIMIT :limit"),
                               {"limit": _MAX_PROJECTS + 1}).all()
    evidence: dict[str, int] = {}
    unassigned = 0
    folder = artifact_root(settings) / "worker_jobs"
    paths = sorted(folder.iterdir()) if folder.is_dir() else []
    jobs = session.execute(text("SELECT id::text, project_id::text FROM worker_jobs WHERE id::text = ANY(:names)"),
                           {"names": [path.name for path in paths[:_MAX_JOBS]]}).all()
    owner = {str(job): str(project) for job, project in jobs}
    for path in paths[:_MAX_JOBS]:
        size = _measure(path)["bytes"] or 0
        project = owner.get(path.name)
        if project is None:
            unassigned += size
        else:
            evidence[project] = evidence.get(project, 0) + size
    workspace = _workspace(settings)
    rows = []
    for identifier, name, root_path in projects[:_MAX_PROJECTS]:
        documents, proof = _documents(str(root_path or ""), workspace), evidence.get(identifier, 0)
        limit = budget.project_budget_bytes.get(identifier)
        kept = None if originals is None else originals.get(identifier, 0)
        used = proof + (documents or 0) + (kept or 0)
        rows.append({"project_id": identifier, "name": name, "document_bytes": documents, "evidence_bytes": proof,
                     "original_bytes": kept,
                     "used_bytes": used, "budget_bytes": limit, "state": _budget_state(used, limit)})
    return {"projects": sorted(rows, key=lambda row: -row["used_bytes"]),
            "evidence_without_known_job_bytes": unassigned,
            "truncated": len(projects) > _MAX_PROJECTS or len(paths) > _MAX_JOBS}


def duplicates(roots: list[Path]) -> dict[str, Any]:
    """Groups of equal files. Only files that share a size are read."""
    by_size: dict[int, list[Path]] = {}
    seen, complete = 0, True
    for root in roots:
        stats = WalkStats(max_entries=_MAX_FILES)
        try:
            for entry in walk_files(root, max_entries=_MAX_FILES, stats=stats):
                if entry.size_bytes:
                    by_size.setdefault(entry.size_bytes, []).append(root / entry.relpath)
                    seen += 1
        except (FsPolicyError, OSError):
            complete = False
        complete = complete and not stats.truncated
    groups: list[tuple[int, str, int]] = []  # extra bytes, digest, copies
    budget = _MAX_HASHED_BYTES
    for size, paths in sorted(by_size.items(), reverse=True):
        if len(paths) < 2:
            continue
        if size * len(paths) > budget:
            complete = False
            continue
        budget -= size * len(paths)
        digests: dict[str, int] = {}
        for path in paths:
            try:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                complete = False
                continue
            digests[digest] = digests.get(digest, 0) + 1
        groups += [(size * (copies - 1), digest, copies) for digest, copies in digests.items() if copies > 1]
    groups.sort(reverse=True)
    return {"files_compared": seen, "complete": complete, "groups_found": len(groups), "action": "REPORT_ONLY",
            "extra_bytes": sum(extra for extra, _, _ in groups),
            "groups": [{"sha256": digest, "bytes": extra // (copies - 1), "copies": copies, "extra_bytes": extra}
                       for extra, digest, copies in groups[:_MAX_GROUPS]]}


def _loopback(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _ollama_tags(url: str) -> bytes:
    with httpx.Client(timeout=2.0, follow_redirects=False, trust_env=False) as client, client.stream(
            "GET", f"{url.rstrip('/')}/api/tags") as response:
        response.raise_for_status()
        body = b""
        for block in response.iter_bytes():
            body += block
            if len(body) > _MAX_TAGS_BYTES:
                raise ValueError("RESPONSE_TOO_LARGE")
    return body


def _ollama(settings: Settings, fetch: Callable[[str], bytes]) -> dict[str, Any]:
    row: dict[str, Any] = {"cache": "ollama", "source": "GET /api/tags", "bytes": None, "models": None}
    if not _loopback(settings.ollama_base_url):
        return {**row, "status": "NOT_THIS_COMPUTER"}
    try:
        models = json.loads(fetch(settings.ollama_base_url))["models"]
        sizes = [int(model["size"]) for model in models]
    except (httpx.HTTPError, OSError):
        return {**row, "status": "NOT_RUNNING"}
    except (ValueError, KeyError, TypeError):
        return {**row, "status": "UNREADABLE"}
    # Models that share layers count them once each, so the disk may hold less than this.
    return {**row, "status": "REPORTED_BY_RUNTIME", "bytes": sum(sizes), "models": len(sizes)}


def _model_root() -> dict[str, Any]:
    try:
        return _measure(load_tools().models.root())
    except ToolError as exc:
        return {"status": exc.code, "bytes": None, "files": None}


def model_caches(settings: Settings, *, fetch: Callable[[str], bytes] = _ollama_tags) -> list[dict[str, Any]]:
    hub = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface") / "hub"
    return [_ollama(settings, fetch),
            {"cache": "pados_model_root", "source": _CATALOG, "models": None, **_model_root()},
            {"cache": "huggingface_hub", "source": "HF_HOME", "models": None, **_measure(hub)}]
