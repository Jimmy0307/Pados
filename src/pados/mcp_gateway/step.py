# SPDX-License-Identifier: AGPL-3.0-only
"""One planned call of an MCP tool: exactly what a person approves, and nothing that can change afterwards.

The digest covers the project, the server (address, program, projects and level), the tool's text and schema, every
argument, the data level and the time limit. The approval in PADOS carries this digest, so an approval of one step is
worthless for any other.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field

from pados.enterprise.classification import DataClassification
from pados.enterprise.secrets import looks_like_secret
from pados.execution.context import canonical_hash
from pados.extensions.json_schema import problems
from pados.extensions.store import ExtensionError, OwnerFile, Record, strings
from pados.mcp_gateway.model import McpServerEntry
from pados.mcp_gateway.registry import usable

MAX_ARGUMENT_TEXT = 2400  # what a person can still read in the approval; longer arguments are refused, not cut
MAX_SUMMARY = 4000
MAX_WHERE = 900
MAX_STEPS = 200
StepStatus = Literal["PROPOSED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED"]


class McpPlanStep(Record):
    step_id: str = Field(pattern=r"^mcpstep-[0-9a-f]{32}$")
    project_id: str
    server_id: str
    server_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    tool: str = Field(min_length=1, max_length=128)
    tool_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    arguments: dict[str, Any]
    classification: DataClassification
    timeout_seconds: float = Field(gt=0, le=300)

    @property
    def digest(self) -> str:
        return canonical_hash(self.model_dump(mode="json"))

    @property
    def task_id(self) -> str:
        return f"mcp-{self.digest}"


class StoredStep(Record):
    step: McpPlanStep
    approval_id: str
    proposed_at: datetime
    status: StepStatus = "PROPOSED"
    code: str | None = None
    result_sha256: str | None = None
    result_bytes: int | None = None


class StoredSteps(Record):
    schema_version: Literal["pados.mcp.steps.v1"] = "pados.mcp.steps.v1"
    steps: tuple[StoredStep, ...] = Field(default=(), max_length=MAX_STEPS)


class StepStore:
    def __init__(self, directory: Path) -> None:
        self._file = OwnerFile(Path(directory) / "mcp-steps.json", StoredSteps, invalid="MCP_STEPS_INVALID")

    def list(self) -> tuple[StoredStep, ...]:
        return self._file.load().steps

    def get(self, step_id: str) -> StoredStep:
        found = next((item for item in self.list() if item.step.step_id == step_id), None)
        if found is None:
            raise ExtensionError("MCP_STEP_NOT_FOUND")
        return found

    def add(self, stored: StoredStep) -> None:
        def edit(current: StoredSteps) -> StoredSteps:
            kept = list(current.steps)
            if len(kept) >= MAX_STEPS:  # the oldest finished one makes room; receipts and audit entries stay
                old = next((item for item in kept if item.status not in ("PROPOSED", "RUNNING")), None)
                if old is None:
                    raise ExtensionError("MCP_STEP_LIMIT_REACHED")
                kept.remove(old)
            return StoredSteps(steps=(*kept, stored))

        self._file.change(edit)

    def move(self, step_id: str, allowed: tuple[StepStatus, ...], change: Callable[[StoredStep], StoredStep]) -> None:
        def edit(current: StoredSteps) -> StoredSteps:
            found = next((item for item in current.steps if item.step.step_id == step_id), None)
            if found is None:
                raise ExtensionError("MCP_STEP_NOT_FOUND")
            if found.status not in allowed:
                raise ExtensionError("MCP_STEP_ALREADY_USED" if found.status != "CANCELLED" else "MCP_STEP_CANCELLED")
            return StoredSteps(steps=tuple(change(item) if item is found else item for item in current.steps))

        self._file.change(edit)


def plan_step(entry: McpServerEntry, tool_name: str, *, project_id: str, project_level: DataClassification,
              arguments: dict[str, Any], timeout_seconds: float) -> McpPlanStep:
    """A step that could be approved, or the reason why it cannot. The project's level is the level of the arguments."""
    tool = usable(entry, tool_name)
    if project_id not in entry.project_ids:
        raise ExtensionError("MCP_SERVER_NOT_FOR_THIS_PROJECT")
    if not entry.max_classification.permits(project_level):
        raise ExtensionError("MCP_DATA_LEVEL_TOO_HIGH_FOR_SERVER")
    if tool.input_schema is None or problems(tool.input_schema, arguments):
        raise ExtensionError("MCP_ARGUMENTS_INVALID")
    if any(looks_like_secret(item) for item in strings(arguments)):
        raise ExtensionError("MCP_ARGUMENTS_CONTAIN_KEY_VALUE")
    if len(argument_text(arguments)) > MAX_ARGUMENT_TEXT:
        raise ExtensionError("MCP_ARGUMENTS_TOO_LONG_TO_REVIEW")
    if not 0 < timeout_seconds <= 300:
        raise ExtensionError("MCP_STEP_TIMEOUT_INVALID")
    return McpPlanStep(step_id=f"mcpstep-{uuid4().hex}", project_id=project_id, server_id=entry.server_id,
                       server_digest=entry.digest, tool=tool.name, tool_digest=tool.digest, arguments=arguments,
                       classification=project_level, timeout_seconds=timeout_seconds)


def argument_text(arguments: dict[str, Any]) -> str:
    """ASCII with escapes: direction marks and look-alike letters cannot hide in front of the person who approves."""
    return json.dumps(arguments, indent=1, sort_keys=True, ensure_ascii=True)


def summary(step: McpPlanStep, entry: McpServerEntry) -> str:
    """The text of the approval: the whole call. The server's own description is not in it; it is a stranger's text."""
    where = entry.url if entry.url is not None else json.dumps(list(entry.command), ensure_ascii=True)
    cut = (f" (CUT: only the first {MAX_WHERE} of {len(where)} characters; pados mcp server list shows all)"
           if len(where) > MAX_WHERE else "")
    name = step.tool.encode("unicode_escape").decode("ascii")
    text = (f"Call one tool of an MCP server, once.\nServer: {step.server_id}\nRuns{cut}: {where[:MAX_WHERE]}\nTool: {name}\n"
            f"Data level sent: {step.classification.value}\nTime limit: {step.timeout_seconds:g} s\n"
            f"Step: {step.step_id}\nArguments:\n{argument_text(step.arguments)}\n"
            "The answer is unverified text of that server.")
    if len(text) > MAX_SUMMARY:
        raise ExtensionError("MCP_ARGUMENTS_TOO_LONG_TO_REVIEW")
    return text
