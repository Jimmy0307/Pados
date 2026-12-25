# SPDX-License-Identifier: AGPL-3.0-only
"""The contained child that reads one untrusted document: ``python -I -B -m ... <limits>``.

Its first action applies its own limits (Linux) or confirms them (the Windows Job Object already holds them). Standard
input is one line with the format name, then the file; standard output is one ASCII JSON document. No exception text,
path or content reaches the parent on failure, only a closed code.
"""
from __future__ import annotations

import json
import sys
from collections.abc import Sequence

from pados.execution.rlimit_exec import EXIT_LIMITS_REFUSED, enter_contained

EXIT_OK, EXIT_BUDGET, EXIT_FAILED = 0, 3, 4


def _reply(payload: bytes) -> dict[str, object]:
    from pados.project_knowledge.parsers import PARSERS, ParseRefused, parse

    kind, _, data = payload.partition(b"\n")
    name = kind.decode("ascii", "replace")
    if name not in PARSERS:
        return {"code": "KNOWLEDGE_FORMAT_UNSUPPORTED"}
    try:
        parsed = parse(name, data)
    except ParseRefused as exc:
        return {"code": exc.code}
    except (RecursionError, ValueError, KeyError, IndexError):  # a file no parser rule foresaw
        return {"code": "KNOWLEDGE_FILE_MALFORMED"}
    return {"title": parsed.title, "warnings": parsed.warnings,
            "units": [[unit.anchor, unit.section, unit.text, unit.source] for unit in parsed.units]}


def main(argv: Sequence[str] | None = None) -> int:
    if not enter_contained(sys.argv[1:] if argv is None else argv):
        return EXIT_LIMITS_REFUSED
    try:
        sys.stdout.write(json.dumps(_reply(sys.stdin.buffer.read())))
        sys.stdout.flush()
    except MemoryError:
        return EXIT_BUDGET
    except Exception:  # noqa: BLE001 - nothing leaves the process
        return EXIT_FAILED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
