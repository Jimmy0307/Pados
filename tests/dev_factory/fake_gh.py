# SPDX-License-Identifier: AGPL-3.0-only
"""A stand-in for GitHub's command line. ``gh.json`` beside it says how to answer; every call is written to ``calls.jsonl``."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(sys.argv[0]).parent


def main() -> int:
    arguments, answers = sys.argv[1:], json.loads((HERE / "gh.json").read_text(encoding="utf-8"))
    body = Path(arguments[arguments.index("--body-file") + 1]).read_text(encoding="utf-8") if "--body-file" in arguments else ""
    with (HERE / "calls.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"arguments": arguments, "body": body}) + "\n")
    answer = answers.get(" ".join(arguments[:2]))
    if answer is None:
        return 1
    if answer == "ENDLESS":
        (HERE / "endless.pid").write_text(str(os.getpid()), encoding="utf-8")
        while True:
            sys.stdout.write("x" * 65536)
    print(answer if isinstance(answer, str) else json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main())
