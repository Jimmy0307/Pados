# SPDX-License-Identifier: AGPL-3.0-only
"""Runs one conversation with a stdio MCP server inside a container of the operating system.

* Windows: the job object of ``pados.execution.windows_job`` (Low integrity: the server cannot write to the owner's
  files; memory, CPU time and number of processes are limited; everything ends with the call). An elevated terminal is
  refused.
* Linux: the bounded process tree of ``pados.dev_factory.process`` with CPU, file size and open file limits. Memory is
  not limited there, and the server runs with the rights of this account. When PADOS is killed, the worker ends the server
  and everything it started (``pados.execution.tree_end``).

Neither one stops the server from reading the owner's files or from using the network. That is why a tool needs an
approval, why every call needs one, and why only data up to the server's level may be sent.

The environment holds a program search path of the system and the variables the owner named, nothing else.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pados.execution.rlimit_exec import runs_as_administrator
from pados.execution.windows_job import ContainedFailure, JobLimits, interpreter_command, run_contained
from pados.extensions.store import RUNS_AS_ADMINISTRATOR, ExtensionError
from pados.mcp_gateway.model import McpServerEntry
from pados.mcp_gateway.permit import UNAVAILABLE, Permit
from pados.mcp_gateway.session import Allowed

WORKER = Path(__file__).with_name("session_worker.py")
START_SECONDS = 20.0  # for the interpreter and the end of the processes, on top of the conversation's own deadline
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_PROCESSES = 16
MEMORY_BYTES = 2 * 1024 * 1024 * 1024
_FAILURES = {ContainedFailure.TIMEOUT: "MCP_TIMEOUT", ContainedFailure.RESOURCE_LIMIT: "MCP_RESOURCE_LIMIT",
             ContainedFailure.ISOLATION_UNAVAILABLE: "MCP_ISOLATION_UNAVAILABLE",
             ContainedFailure.START_FAILED: "MCP_SPAWN_FAILED"}


def named_values(names: tuple[str, ...]) -> dict[str, str]:
    """The values of the variables the owner named; a missing one stops the call instead of surprising the server."""
    found = {name: os.environ.get(name) for name in names}
    if any(value is None for value in found.values()):
        raise ExtensionError("MCP_SERVER_ENV_MISSING")
    return {name: value for name, value in found.items() if value is not None}


def child_environment(env_names: tuple[str, ...]) -> dict[str, str]:
    root = os.environ.get("SYSTEMROOT", "")
    base = {"SYSTEMROOT": root, "PATH": f"{root}\\System32"} if sys.platform == "win32" else {"PATH": "/usr/bin:/bin"}
    return {**base, **named_values(env_names)}


def _windows(argv: list[str], env: Mapping[str, str], data: bytes, seconds: float) -> bytes:
    program, environment = interpreter_command(argv, env)
    done = run_contained(program, stdin=data, env=environment, wall_seconds=seconds, max_stdout_bytes=MAX_OUTPUT_BYTES,
                         limits=JobLimits(memory_bytes=MEMORY_BYTES, cpu_seconds=int(seconds) + 1, processes=MAX_PROCESSES),
                         max_stderr_bytes=64 * 1024)
    if done.failure is ContainedFailure.ISOLATION_UNAVAILABLE and runs_as_administrator():
        raise ExtensionError(RUNS_AS_ADMINISTRATOR)
    if done.failure is not None:
        raise ExtensionError(_FAILURES.get(done.failure, "MCP_WORKER_FAILED"))
    return done.stdout


def _posix(argv: list[str], env: Mapping[str, str], data: bytes, seconds: float) -> bytes:
    from pados.dev_factory.plan import FactoryError
    from pados.dev_factory.process import bounded

    with tempfile.TemporaryDirectory(prefix="pados-mcp-") as folder:
        try:
            done = bounded(argv, cwd=Path("/"), env=env, data=data, timeout=seconds, logs=Path(folder))
        except FactoryError as exc:
            unsupported = exc.code == "PLATFORM_CANNOT_CONTAIN_AGENTS"
            raise ExtensionError("MCP_ISOLATION_UNAVAILABLE" if unsupported else "MCP_SPAWN_FAILED") from None
    if done.stopped is not None:
        raise ExtensionError("MCP_TIMEOUT")
    return done.output


def converse_contained(entry: McpServerEntry, work: Mapping[str, Any], timeout_seconds: float,
                       allowed: Allowed | None = None) -> dict[str, Any]:
    if allowed is None:
        return run_worker(WORKER, entry.command, entry.env_names, work, timeout_seconds)
    try:
        permit = Permit(allowed)
    except OSError:
        raise ExtensionError(UNAVAILABLE) from None
    with permit:
        return run_worker(WORKER, entry.command, entry.env_names, {**work, "permit": permit.address}, timeout_seconds)


def run_worker(worker: Path, command: tuple[str, ...], env_names: tuple[str, ...], work: Mapping[str, Any],
               timeout_seconds: float) -> dict[str, Any]:
    """Run a PADOS worker in the container; it starts ``command`` as its child and answers with one document."""
    env = child_environment(env_names)
    seconds = timeout_seconds + START_SECONDS
    data = json.dumps({**work, "argv": list(command), "timeout_seconds": timeout_seconds,
                       "cpu_seconds": int(seconds) + 1, "parent": os.getpid()}, ensure_ascii=True).encode("ascii")
    argv = [sys.executable, "-I", "-B", str(worker)]
    raw = (_windows if sys.platform == "win32" else _posix)(argv, env, data, seconds)
    try:
        document = json.loads(raw)
    except ValueError:
        raise ExtensionError("MCP_WORKER_FAILED") from None
    if not isinstance(document, dict) or document.get("ok") is not True:
        code = document.get("code") if isinstance(document, dict) else None
        raise ExtensionError(code if isinstance(code, str) and code.startswith("MCP_") else "MCP_WORKER_FAILED")
    return document
