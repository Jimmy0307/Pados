# SPDX-License-Identifier: AGPL-3.0-only
"""The typed inputs and the output files of one job, next to its handoff in the job folder.

Inputs come only from the stored request the approval names (``pados.work_kinds.inputs``), never from the caller. An
output becomes a job artifact only when its kind declares the name and its bytes have the digest the tool reported; the
list of outputs with their digests is a ``result_manifest``, which the execution receipt covers.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from pados.enterprise.classification import parse_classification
from pados.project_knowledge.service import KnowledgeService
from pados.work_kinds import inputs, kept_plan
from pados.work_kinds.project_checks import registered_checks
from pados.work_kinds.registry import kind_of_command
from pados.work_kinds.runner import OUTPUTS

OUTPUT_PREFIX = "output:"
MANIFEST = "output_manifest.json"


@contextmanager
def knowledge_reader(settings: Any) -> Iterator[KnowledgeService]:
    service = KnowledgeService(settings)
    try:
        yield service
    finally:
        service.dispose()


def _register(session: Session, job: Mapping[str, Any], artifact_type: str, path: Path) -> None:
    session.execute(text(
        "INSERT INTO worker_job_artifacts(job_id, project_id, artifact_type, path, sha256) "
        "VALUES (CAST(:job AS uuid), CAST(:project AS uuid), :type, :path, :sha256)"),
        {"job": str(job["id"]), "project": str(job["project_id"]), "type": artifact_type, "path": path.as_posix(),
         "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})


def _kept_work(session: Session, request_id: str) -> inputs.KeptWork:
    """Reads the work of a plan that is kept with its goal, for the request that names it."""
    def _read(named: Mapping[str, Any]) -> Mapping[str, Any]:
        row = session.execute(text(
            "SELECT p.task_graph, g.content_hash FROM project_plans p JOIN project_goals g ON g.id = p.project_goal_id "
            "WHERE p.project_goal_id = CAST(:goal AS uuid) AND p.task_graph->>'request_id' = :request LIMIT 1"),
            {"goal": str(named["goal_version_id"]), "request": request_id}).mappings().first()
        if row is None:
            raise kept_plan.KeptPlanChanged("PLAN_CONTENT_CHANGED")
        work: Mapping[str, Any] = kept_plan.content(named, row["task_graph"], goal_hash=str(row["content_hash"]))["work"]
        return work

    return _read


def prepare_inputs(session: Session, settings: Any, *, job: Mapping[str, Any], body: str, sequence: int | None,
                   folder: Path) -> None:
    if sequence is None:
        return
    level = session.execute(text("SELECT classification FROM projects WHERE id = CAST(:id AS uuid)"),
                            {"id": str(job["project_id"])}).scalar_one()
    with knowledge_reader(settings) as reader:
        path = inputs.write_job_inputs(folder, body, sequence, project_id=str(job["project_id"]),
                                       level=parse_classification(level), reader=lambda: reader,
                                       kept=_kept_work(session, str(job["request_id"])),
                                       checks=lambda: registered_checks(settings))
    if path is not None:
        _register(session, job, "inputs", path)


def _reported(evidence: str) -> list[dict[str, Any]]:
    try:
        files = json.loads(evidence)["files"]
    except (ValueError, KeyError, TypeError):
        return []
    return [item for item in files if isinstance(item, dict)] if isinstance(files, list) else []


def register_outputs(session: Session, *, job: Mapping[str, Any], command: str, evidence: str,
                     folder: Path) -> str | None:
    """Record the files a kind wrote. Returns a code when they are not what the tool reported."""
    kind = kind_of_command(command)
    if kind is None:
        return None
    declared = {item.name for item in kind.outputs}
    target = folder / OUTPUTS
    present = {path.name for path in target.iterdir()} if target.is_dir() else set()
    reported = {str(item.get("name")): item for item in _reported(evidence)}
    if present != set(reported) or not present <= declared:
        return "WORK_OUTPUT_NOT_AS_DECLARED"
    for name, item in reported.items():
        if hashlib.sha256((target / name).read_bytes()).hexdigest() != item.get("sha256"):
            return "WORK_OUTPUT_DIGEST_MISMATCH"
    if not present:
        return None
    manifest = folder / MANIFEST
    manifest.write_text(json.dumps({"schema": "pados.work-outputs.v1", "job_id": str(job["id"]), "kind": kind.kind_id,
                                    "kind_version": kind.version, "files": [reported[name] for name in sorted(reported)]},
                                   sort_keys=True), encoding="utf-8")
    _register(session, job, "result_manifest", manifest)
    for name in sorted(present):
        _register(session, job, f"{OUTPUT_PREFIX}{name}", target / name)
    return None
