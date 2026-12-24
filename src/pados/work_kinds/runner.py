# SPDX-License-Identifier: AGPL-3.0-only
"""Runs one deterministic kind in its own process: ``python -I runner.py <command id> <job folder>``.

Reads ``inputs.json`` of the job folder, writes the files the kind declares under ``outputs/`` and nothing else.
Standard output is exactly a ``pados.capability-outcome.v1`` document; the evidence goes to standard error. A refused
input is an UNRESOLVED outcome with its code; only a crash ends with another exit code.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # isolated mode ignores PYTHONPATH, so use the installation this file belongs to
    sys.path[0:0] = [str(Path(__file__).resolve().parents[2])]

from pados.work_kinds.contract import (
    OUTPUT_MAX_BYTES,
    Document,
    Outcome,
    Passage,
    ToolInput,
    ToolRefused,
    WorkKind,
)
from pados.work_kinds.registry import kind_of_command

SCHEMA = "pados.capability-outcome.v1"
INPUTS, OUTPUTS = "inputs.json", "outputs"


def _document(raw: dict[str, Any]) -> Document:
    return Document(**{**raw, "warnings": tuple(raw["warnings"]), "passages": tuple(Passage(**item) for item in raw["passages"])})


def read_input(raw: dict[str, Any]) -> ToolInput:
    if raw.get("refused"):
        raise ToolRefused(str(raw["refused"]))
    return ToolInput(title=str(raw["title"]), text=str(raw["text"]), values=raw["values"],
                     documents={name: tuple(_document(item) for item in items)
                                for name, items in raw["documents"].items()})


def run(kind: WorkKind, folder: Path) -> tuple[Outcome, dict[str, Any]]:
    if not (folder / INPUTS).is_file():
        raise ToolRefused("WORK_INPUTS_MISSING")
    given = read_input(json.loads((folder / INPUTS).read_text(encoding="utf-8")))
    if kind.tool is None:
        raise ToolRefused("WORK_KIND_HAS_NO_TOOL")
    result = kind.tool(given)
    declared = {item.name: item for item in kind.outputs}
    missing = [item.name for item in kind.outputs if item.always and item.name not in result.files]
    if set(result.files) - set(declared) or missing:
        raise ToolRefused("WORK_OUTPUT_NOT_AS_DECLARED")
    if sum(map(len, result.files.values())) > OUTPUT_MAX_BYTES:
        raise ToolRefused("OUTPUT_TOO_LARGE")
    target = folder / OUTPUTS
    target.mkdir()
    for name, data in result.files.items():
        (target / name).write_bytes(data)
    files = [{"name": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
              "media_type": declared[name].media_type} for name, data in result.files.items()]
    return result.outcome, {**result.evidence, "kind": kind.kind_id, "kind_version": kind.version, "files": files}


def main(arguments: list[str]) -> int:
    command, folder = arguments
    try:
        kind = kind_of_command(command)
        if kind is None:
            raise ToolRefused("WORK_KIND_UNKNOWN")
        outcome, report = run(kind, Path(folder))
    except ToolRefused as exc:
        outcome, report = Outcome.UNRESOLVED, {"error": exc.code, "where": exc.where, "files": []}
    sys.stdout.write(json.dumps({"schema_version": SCHEMA, "outcome": outcome.value}, sort_keys=True))
    sys.stderr.write(json.dumps(report, sort_keys=True))  # ASCII: the parent reads it in the system's encoding
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
