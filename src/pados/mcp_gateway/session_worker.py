# SPDX-License-Identifier: AGPL-3.0-only
"""The contained side of a call to a stdio MCP server. Started by ``containment``, never by hand.

The bounded runner hands over all input at once and collects the output at the end, but an MCP server needs a
conversation. So this small PADOS program is what the runner contains: it starts the server as its child, talks to it,
and writes one JSON document. Parent, server and everything the server starts lie in the same container and end with it,
also when PADOS itself is killed (Windows: the job object; Linux: ``pados.execution.tree_end``).

Started by its file path in isolated mode, so neither the current folder nor ``PYTHONPATH`` chooses the code; the line
below finds the PADOS this file belongs to.
"""
from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pados.capability_loop.mcp_stdio import McpError, StdioMcpClient  # noqa: E402
from pados.execution.tree_end import tree_ends_with  # noqa: E402
from pados.mcp_gateway.permit import ask_permit  # noqa: E402
from pados.mcp_gateway.session import Clock, converse  # noqa: E402

MAX_REQUEST_BYTES = 1024 * 1024
MAX_MESSAGE_BYTES = 2 * 1024 * 1024
_LAUNCHER = "__PYVENV_LAUNCHER__"  # meant for this interpreter; another Python started by the server must not see it


def limit(cpu_seconds: int) -> None:
    """POSIX: limits every process below inherits. Windows has them in the job object."""
    if sys.platform == "win32":
        return
    import resource

    for name, most in ((resource.RLIMIT_CPU, cpu_seconds), (resource.RLIMIT_CORE, 0),
                       (resource.RLIMIT_FSIZE, 64 * 1024 * 1024), (resource.RLIMIT_NOFILE, 512)):
        _, hard = resource.getrlimit(name)
        value = most if hard == resource.RLIM_INFINITY else min(most, hard)
        resource.setrlimit(name, (value, value))


def client_for(argv: list[str]) -> StdioMcpClient:
    environment = {key: value for key, value in os.environ.items() if key != _LAUNCHER}
    return StdioMcpClient(argv, max_message_bytes=MAX_MESSAGE_BYTES, env=environment)


def run(work: dict[str, Any]) -> dict[str, Any]:
    clock = Clock(float(work["timeout_seconds"]))
    client = client_for(work["argv"])
    permit = work.get("permit")
    try:
        opened = client.start(timeout_seconds=clock.left())
        return converse(lambda method, params, left: client.request(method, params, timeout_seconds=left), opened,
                        work, clock, None if permit is None else lambda: ask_permit(permit, clock))
    finally:
        client.close()


def main(perform: Callable[[dict[str, Any]], dict[str, Any]] = run) -> int:
    try:
        work = json.loads(sys.stdin.buffer.read(MAX_REQUEST_BYTES))
        if not tree_ends_with(int(work["parent"])):
            raise McpError("MCP_ISOLATION_UNAVAILABLE")
        limit(int(work["cpu_seconds"]))
        document = {"ok": True, **perform(work)}
    except McpError as exc:
        document = {"ok": False, "code": exc.code}
    except Exception:  # noqa: BLE001 - one closed code; the parent never sees a traceback
        document = {"ok": False, "code": "MCP_WORKER_FAILED"}
    sys.stdout.buffer.write(json.dumps(document, ensure_ascii=True).encode("ascii"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
