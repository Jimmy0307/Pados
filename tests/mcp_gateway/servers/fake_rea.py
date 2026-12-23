"""A stand-in for REA's MCP server. It opens what it is told and reports a runtime catalogue."""
from __future__ import annotations

import json
import sys

VERSION = sys.argv[1] if len(sys.argv) > 1 else "6.4.0"
SESSION = {"result": {"capabilities": {}, "tool_availability": {"groups": [{"names": ["binary_overview"], "available": True}]},
                      "server_identity": {"package": {"name": "rea-agents", "version": VERSION},
                                          "catalog": {"digests": {"combined_sha256": "a" * 64}}}}}

for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    if message["method"] == "initialize":
        result = {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {}, "serverInfo": {}}
    elif message["params"]["name"] == "open_binary":
        with open(message["params"]["arguments"]["path"], "rb") as handle:
            handle.read(4)
        result = {"content": [], "structuredContent": {"result": {}}}
    else:
        result = {"content": [], "structuredContent": SESSION}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
