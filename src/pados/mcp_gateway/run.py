# SPDX-License-Identifier: AGPL-3.0-only
"""Propose a call, wait for a person's approval in the Control Center, run it once.

``Gateway`` uses the existing control approvals and event log. It never decides an approval.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from sqlalchemy.exc import NoResultFound, SQLAlchemyError
from sqlalchemy.orm import Session

from pados.capability.artifacts import ArtifactRef, ObjectStoreArtifacts
from pados.capability.executor import ExecutionRefused
from pados.config import Settings
from pados.control.service import append_sync_event, create_approval, get_approval
from pados.db.engine import session_scope
from pados.enterprise.secrets import redact as without_secrets
from pados.extensions.store import ExtensionError
from pados.identity.fs_security import make_private_directory
from pados.mcp_gateway.connect import call_tool
from pados.mcp_gateway.fabric import ARGUMENTS_KIND, JSON_TYPE, RESULT_KIND, Call, StepRun, canonical, execute_step
from pados.mcp_gateway.model import McpServerEntry, PinnedTool
from pados.mcp_gateway.registry import ServerStore, usable
from pados.mcp_gateway.step import McpPlanStep, StepStore, StoredStep, plan_step, summary
from pados.mcp_server.data import ControlData, ProjectFacts

Scope = Callable[[Settings], AbstractContextManager[Session]]


@dataclass(frozen=True)
class StepOutcome:
    status: str
    code: str | None
    reported: str | None  # what the tool said about its own error; untrusted
    result: dict[str, Any] | None  # the stored record; untrusted


class Gateway:
    def __init__(self, settings: Settings, directory: Path, *, scope: Scope = session_scope,
                 call: Call | None = None) -> None:
        self._settings, self._directory, self._scope, self._call = settings, Path(directory), scope, call
        self.servers, self.steps = ServerStore(self._directory), StepStore(self._directory)

    @property
    def _work(self) -> Path:
        return self._directory / "mcp-work"

    def _project(self, project_id: str) -> ProjectFacts:
        try:
            found = ControlData(self._settings, self._scope).projects((project_id,))
        except SQLAlchemyError:
            raise ExtensionError("MCP_PROJECT_CHECK_FAILED") from None
        if not found:
            raise ExtensionError("MCP_PROJECT_NOT_FOUND")
        if found[0].status != "ACTIVE":
            raise ExtensionError("MCP_PROJECT_NOT_ACTIVE")
        return found[0]

    def propose(self, server_id: str, tool: str, *, project_id: str, arguments: dict[str, Any],
                timeout_seconds: float = 60.0) -> StoredStep:
        """A pending approval with the whole call in it. Nothing is sent to the server."""
        entry, project = self.servers.get(server_id), self._project(project_id)
        step = plan_step(entry, tool, project_id=project.project_id, project_level=project.classification,
                         arguments=arguments, timeout_seconds=timeout_seconds)
        try:
            with self._scope(self._settings) as session:
                approval = create_approval(session, {
                    "project_id": step.project_id, "proposal_hash": step.digest,
                    "proposal_summary": summary(step, entry), "idempotency_key": step.step_id})
        except SQLAlchemyError:
            raise ExtensionError("MCP_APPROVAL_UNAVAILABLE") from None
        stored = StoredStep(step=step, approval_id=str(approval["id"]), proposed_at=datetime.now(UTC))
        self.steps.add(stored)
        return stored

    def approval_problem(self, stored: StoredStep) -> str | None:
        """Why the approval does not allow this step at this moment; None when it does."""
        try:
            project = self._project(stored.step.project_id)
            if project.classification is not stored.step.classification:
                return "MCP_PROJECT_LEVEL_CHANGED"  # the person approved sending data of another level
            with self._scope(self._settings) as session:
                found = get_approval(session, stored.approval_id)
        except ExtensionError as exc:
            return exc.code
        except (NoResultFound, SQLAlchemyError):
            return "MCP_APPROVAL_UNAVAILABLE"
        if str(found["project_id"]) != stored.step.project_id or found["proposal_hash"] != stored.step.digest:
            return "MCP_STEP_APPROVAL_MISMATCH"
        if found["status"] != "APPROVED":
            return "MCP_STEP_WAITS_FOR_APPROVAL" if found["status"] == "PENDING" else "MCP_STEP_NOT_APPROVED"
        decided = found["decided_at"]
        ttl = timedelta(seconds=self._settings.approval_ttl_seconds)
        if not isinstance(decided, datetime) or decided + ttl <= datetime.now(UTC):
            return "MCP_STEP_APPROVAL_EXPIRED"
        return None

    def _check(self, stored: StoredStep) -> None:
        """Everything the approval stood for, read again: the approval, the step, the server and the tool."""
        if problem := self.approval_problem(stored):
            raise ExtensionError(problem)
        current = self.steps.get(stored.step.step_id)
        if current.step != stored.step or current.status == "CANCELLED":
            raise ExtensionError("MCP_STEP_CANCELLED")
        entry = self.servers.get(stored.step.server_id)
        self._same(stored.step, entry)

    @staticmethod
    def _same(step: McpPlanStep, entry: McpServerEntry) -> PinnedTool:
        """The tool of exactly the server and the text the approval names."""
        if entry.digest != step.server_digest:
            raise ExtensionError("MCP_SERVER_CHANGED_SINCE_APPROVAL")
        tool = usable(entry, step.tool)
        if tool.digest != step.tool_digest:
            raise ExtensionError("MCP_TOOL_CHANGED")
        return tool

    def _record(self, step: McpPlanStep, event: str, **facts: Any) -> None:
        """Digests and codes only: the event log carries no argument and no answer."""
        with self._scope(self._settings) as session:
            append_sync_event(session, step.project_id, event, {
                "step_id": step.step_id, "step_digest": step.digest, "server_id": step.server_id,
                "tool_digest": step.tool_digest, **facts})

    def run(self, step_id: str) -> StepOutcome:
        """Run an approved step. The approval is used up even when the server fails; a second try needs a new step."""
        stored = self.steps.get(step_id)
        if stored.status != "PROPOSED":
            raise ExtensionError("MCP_STEP_CANCELLED" if stored.status == "CANCELLED" else "MCP_STEP_ALREADY_USED")
        self._check(stored)
        make_private_directory(self._work)
        self.steps.move(step_id, ("PROPOSED",), lambda item: item.model_copy(update={"status": "RUNNING"}))
        try:
            self._record(stored.step, "MCP_STEP_STARTED", approval_id=stored.approval_id)
        except Exception:  # noqa: BLE001 - what cannot be recorded does not happen; nothing was sent yet
            self.steps.move(step_id, ("RUNNING",), lambda item: item.model_copy(update={"status": "PROPOSED"}))
            raise ExtensionError("MCP_AUDIT_UNAVAILABLE") from None
        try:
            ran, code = self._execute(stored), None
        except (ExtensionError, ExecutionRefused) as exc:
            ran, code = None, exc.code
        except Exception:  # noqa: BLE001 - a closed code; the step is never left without an end
            ran, code = None, "MCP_STEP_FAILED"
        return self._finish(stored, ran, code)

    def _execute(self, stored: StoredStep) -> StepRun:
        step, entry = stored.step, self.servers.get(stored.step.server_id)
        tool = self._same(step, entry)  # this entry is the one that gets called, so this one is compared
        arguments = ObjectStoreArtifacts(self._work / "objects").put(
            canonical(step.arguments), media_type=JSON_TYPE, kind=ARGUMENTS_KIND)
        def authorised() -> None:
            self._check(stored)

        return execute_step(step, stored.approval_id, entry, tool, arguments=arguments,
                            directory=self._work, authorised=authorised,
                            call=self._call or partial(call_tool, allowed=authorised))

    def _finish(self, stored: StoredStep, ran: StepRun | None, code: str | None) -> StepOutcome:
        step = stored.step
        output = ran.output if ran is not None and ran.result.failure_code is None else None
        if ran is not None and output is None:
            code = (ran.result.failure_code or "MCP_STEP_FAILED").removeprefix("call:")  # the plan's only stage
        status = "COMPLETED" if output is not None else "FAILED"
        self.steps.move(step.step_id, ("RUNNING",), lambda item: item.model_copy(update={
            "status": status, "code": code, "result_sha256": output.sha256 if output else None,
            "result_bytes": output.size_bytes if output else None}))
        if output is not None:
            with suppress(ExtensionError):  # the server was removed while it answered; the result stands
                self.servers.validated(step.server_id, step.tool, step.tool_digest)
        try:
            self._record(step, f"MCP_STEP_{status}", code=code, result_sha256=output.sha256 if output else None,
                         receipt_sha256=ran.receipt.sha256 if ran is not None else None)
        except Exception:  # noqa: BLE001 - it did run; the stored step and the started event say so
            code = code or "MCP_AUDIT_UNAVAILABLE"
        reported = without_secrets(ran.reported) if ran is not None and ran.reported else None
        return StepOutcome(status, code, reported, self.result(step.step_id))

    def result(self, step_id: str) -> dict[str, Any] | None:
        """The stored answer of a completed step, checked against its digest."""
        stored = self.steps.get(step_id)
        if stored.result_sha256 is None or stored.result_bytes is None:
            return None
        ref = ArtifactRef(sha256=stored.result_sha256, media_type=JSON_TYPE, size_bytes=stored.result_bytes,
                          kind=RESULT_KIND)
        found: dict[str, Any] = json.loads(ObjectStoreArtifacts(self._work / "objects").get(ref))
        return found

    def cancel(self, step_id: str) -> None:
        self.steps.move(step_id, ("PROPOSED",), lambda item: item.model_copy(update={"status": "CANCELLED"}))
