# SPDX-License-Identifier: AGPL-3.0-only
"""The one decision about what a Remote answer may say of a project: ``shown``.

Every row that leaves goes through it. A row is shown as it is only when the level of its project NOW and every level that
was frozen into it (its request, its result, its upload) are at most INTERNAL. Otherwise it is closed: only fields named in
``KEPT`` stay, and of those only ids, codes, times, digests and numbers. A new field is therefore withheld until somebody
adds it here. An unknown, missing or unreadable level closes the row too.

The name of a compute node is not text of a project and is not decided here (``compute_node.visibility``).
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from pados.enterprise.classification import DataClassification, parse_classification

FROZEN = "frozen_levels"  # levels stored with the row; read here and never sent
_OPEN = frozenset({DataClassification.PUBLIC, DataClassification.INTERNAL})
KEPT = frozenset({
    # runs and results
    "run_id", "project_id", "status", "progress_status", "semantic_commit_status", "human_action_required", "started_at",
    "finished_at", "approval_ref", "kind", "controls", "artifacts", "receipt_id", "output_content_hash",
    "input_manifest_hash", "input_scope_version", "attempt", "completed_at", "candidate_digest", "verification_digest",
    "sections",
    # sent tasks
    "request_id", "task_id", "classification", "priority", "deadline", "scope_version_ref", "decomposition_status",
    "work_request_status", "created_at", "goals", "goal_id", "required_capabilities", "dependencies", "stage", "assignments",
    "receipts", "more_not_listed", "job_id", "worker_id", "worker_type", "capability", "error_code", "queued_at", "sha256",
    # uploads
    "staged_id", "size_bytes", "state", "scan_status", "reasons", "source", "channel", "actor_id", "received_at", "ref",
    # the graph of a result
    "nodes", "edges", "node_id", "source_id", "target_id", "projection_id", "authority", "source_hashes",
    "protocol_version", "schema_version"})
_BUILT_IN = frozenset({"work_kind"})  # texts of PADOS itself, the same for every project
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,99}")  # a worker writes this field: anything but a code is text
_CLOSED_TEXT = re.compile(r"[A-Za-z0-9_.:+\-/]{0,200}|\d{4}-\d\d-\d\d \d\d:\d\d[\d:.+\-]*")


def _open(level: object) -> bool:
    try:
        return parse_classification(level) in _OPEN
    except (TypeError, ValueError):
        return False


def _field(key: str, value: object) -> object:
    if key in _BUILT_IN:
        return value
    if key == "error_code":
        return value if isinstance(value, str) and _CODE.fullmatch(value) else None
    return _closed(value) if key in KEPT else None


def _closed(value: object) -> object:
    if isinstance(value, Mapping):
        return {key: _field(key, item) for key, item in value.items()}
    if isinstance(value, str):
        return value if _CLOSED_TEXT.fullmatch(value) else None
    if isinstance(value, list | tuple | set | frozenset):
        return [_closed(item) for item in value]
    return value


def _unnamed(graph: Mapping[str, Any]) -> dict[str, Any]:
    """Node ids can hold the name of a file or a step: they are numbered, and the edges follow."""
    names = {node["node_id"]: f"node:{number}" for number, node in enumerate(graph["nodes"], 1)}
    return {**graph, "nodes": [{**node, "node_id": names[node["node_id"]]} for node in graph["nodes"]],
            "edges": [{**edge, "source_id": names[edge["source_id"]], "target_id": names[edge["target_id"]]}
                      for edge in graph["edges"]]}


def shown(row: Mapping[str, Any], level: object) -> dict[str, Any]:
    """``row`` as it may leave. ``level``: the level of its project now, None when the project is unknown."""
    frozen: Sequence[object] = row.get(FROZEN) or ()
    levels = [level, *frozen, *([row["classification"]] if "classification" in row else [])]
    out = {key: value for key, value in row.items() if key != FROZEN}
    if all(_open(item) for item in levels):
        return out
    closed = _closed(_unnamed(out) if "nodes" in out and "edges" in out else out)
    return dict(closed) if isinstance(closed, Mapping) else {}
