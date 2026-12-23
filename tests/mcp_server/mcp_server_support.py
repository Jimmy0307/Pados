"""A fake PADOS behind the real MCP host, and the published message schemas."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pados.enterprise.classification import DataClassification
from pados.extensions.json_schema import problems
from pados.mcp_server.clients import READ_SCOPES, ClientStore, Scope
from pados.mcp_server.data import Draft, ProjectFacts
from pados.mcp_server.host import INSTRUCTIONS, PadosToolHost
from pados.mcp_server.protocol import McpServer
from pados.project_knowledge.errors import KnowledgeError

MINE = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
GOAL = "33333333-3333-4333-8333-333333333333"
OPEN_EVIDENCE = "44444444-4444-4444-8444-444444444444"
SECRET_EVIDENCE = "55555555-5555-4555-8555-555555555555"
SPEC = Path(__file__).parent / "spec"
ALL_SCOPES: tuple[Scope, ...] = (*READ_SCOPES, "drafts:write")


def spec_problems(version: str, definition: str, message: Any) -> list[str]:
    """Why a message does not fit the published schema of this protocol version."""
    document = json.loads((SPEC / f"mcp-{version}.json").read_text(encoding="utf-8"))
    group = "definitions" if "definitions" in document else "$defs"
    return problems({group: document[group], "$ref": f"#/{group}/{definition}"}, message)


@dataclass
class FakeData:
    levels: dict[str, DataClassification] = field(default_factory=lambda: {
        MINE: DataClassification.PUBLIC, OTHER: DataClassification.PUBLIC})
    audits: list[tuple[str | None, dict[str, Any]]] = field(default_factory=list)
    drafts: list[Draft] = field(default_factory=list)
    touched: list[str] = field(default_factory=list)
    goal_text: str = "Ship the report"
    audit_fails: bool = False

    def projects(self, project_ids: tuple[str, ...]) -> list[ProjectFacts]:
        return [ProjectFacts(item, f"Project {item[0]}", "ACTIVE", self.levels[item])
                for item in project_ids if item in self.levels]

    def goals(self, project_id: str) -> list[dict[str, Any]]:
        self.touched.append(project_id)
        return [{"id": GOAL, "objective": self.goal_text}]

    def tasks(self, project_id: str, goal_id: str) -> list[dict[str, Any]]:
        self.touched.append(project_id)
        return [{"id": str(number), "title": "x" * 5000} for number in range(100)]

    def decisions(self, project_id: str) -> list[dict[str, Any]]:
        self.touched.append(project_id)
        return []

    def search(self, project_id: str, query: str, ceiling: DataClassification, limit: int) -> dict[str, Any]:
        self.touched.append(project_id)
        return {"mode": "KEYWORD", "some_documents_withheld": True, "ceiling_seen": ceiling.value,
                "results": [{"evidence_id": OPEN_EVIDENCE, "quote": "42 units"}][:limit]}

    def evidence(self, project_id: str, evidence_id: str) -> dict[str, Any]:
        self.touched.append(project_id)
        level = {OPEN_EVIDENCE: "PUBLIC", SECRET_EVIDENCE: "CONFIDENTIAL"}.get(evidence_id)
        if level is None:
            raise KnowledgeError("KNOWLEDGE_NOT_FOUND")
        return {"evidence_id": evidence_id, "classification": level, "quote": "the secret plan"}

    def submit(self, project_id: str, draft: Draft, audit: dict[str, Any]) -> dict[str, Any]:
        self.drafts.append(draft)
        return {"task_id": "t-1", "goal_id": draft.goal_id}

    def record(self, project_id: str | None, audit: dict[str, Any]) -> None:
        if self.audit_fails:
            raise RuntimeError("password=hunter2 host=db.internal")
        self.audits.append((project_id, audit))


@dataclass
class Connection:
    """A client's side of one connection."""

    server: McpServer
    data: FakeData
    store: ClientStore
    number: int = 0

    def ask(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.number += 1
        line = json.dumps({"jsonrpc": "2.0", "id": self.number, "method": method, "params": params or {}})
        reply = self.server.handle(line.encode("utf-8"))
        assert reply is not None and reply.endswith(b"\n") and reply.count(b"\n") == 1
        found = json.loads(reply)
        assert found["id"] == self.number
        return found

    def start(self, version: str = "2025-11-25") -> dict[str, Any]:
        found = self.ask("initialize", {"protocolVersion": version, "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "1"}})
        assert self.server.handle(b'{"jsonrpc":"2.0","method":"notifications/initialized"}') is None
        return found

    def call(self, name: str, **arguments: Any) -> tuple[bool, dict[str, Any]]:
        result = self.ask("tools/call", {"name": name, "arguments": arguments})["result"]
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        return result["isError"], result["structuredContent"]


def connect(tmp_path: Path, *, scopes: tuple[Scope, ...] = ALL_SCOPES,
            level: DataClassification = DataClassification.PUBLIC, data: FakeData | None = None) -> Connection:
    store = ClientStore(tmp_path / "extensions")
    _, token = store.add("test-client", (MINE,), scopes=scopes, max_classification=level)
    found = data or FakeData()
    host = PadosToolHost(lambda: store.authenticate(token), found)
    return Connection(McpServer(host, name="pados", version="1", instructions=INSTRUCTIONS), found, store)
