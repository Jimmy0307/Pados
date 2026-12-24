# SPDX-License-Identifier: AGPL-3.0-only
"""Stand-ins for the two agent programs, called like the real ones: ``fake_agents.py codex|claude ARGUMENTS``.

They answer the factory's protocol without a model, a sign-in or a network. ``SLOW`` beside this file makes a worker
wait until it is ended, so that a stop has something to stop.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def _answer(prompt: str) -> str:
    asked = json.loads(prompt)
    if "complete_diff" in asked:
        return json.dumps({"verdict": "PASS", "findings": []})
    marker = Path(sys.argv[0]).with_name("SLOW")
    if marker.exists():
        marker.with_name("WORKING").touch()
        time.sleep(120)
    return json.dumps({"edits": [{"path": asked["you_may_change_only"][0], "content": "A = 1\n"}]})


def _recorded(arguments: str) -> bool:
    """The inspection: send one request with the tools this program would offer."""
    found = re.search(r"http://127\.0\.0\.1:[0-9]+/v1", arguments)
    if found is None:
        return False
    body = json.dumps({"tools": [{"type": "function", "name": "update_plan"}]}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(f"{found[0]}/responses", data=body, method="POST"), timeout=20)
    except urllib.error.HTTPError:
        pass
    return True


def main() -> None:
    program, arguments = sys.argv[1], " ".join(sys.argv[2:])
    if "--version" in arguments:
        print("fake 1.0")
        return
    prompt = sys.stdin.buffer.read().decode("utf-8")
    if program == "codex":
        if not _recorded(arguments):
            print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": _answer(prompt)}}))
        return
    print(json.dumps({"type": "system", "subtype": "init", "tools": [], "mcp_servers": []}))
    print(json.dumps({"type": "result", "is_error": False, "result": _answer(prompt)}))


if __name__ == "__main__":
    main()
