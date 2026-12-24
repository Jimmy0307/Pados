# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path

from pados.memory.security import assert_no_secret
from pados.operability.resilience import DeadlineExceeded, capped_timeout
from pados.operability.stop_signal import POLL_SECONDS, StepStopped, is_watched, stop_reason
from pados.work_kinds import runner
from pados.work_kinds.registry import kind_of_command
from pados.worker.schemas import CommandInvocation, ErrorCode

PARENT_DEADLINE_EXCEEDED = "PARENT_DEADLINE_EXCEEDED"
TOOL_NOT_INSTALLED = "TOOL_NOT_INSTALLED"
ONLY_AS_PROJECT_CHECK = "COMMAND_RUNS_ONLY_AS_A_PROJECT_CHECK"

SAFE_ENV = {"PYTHONPATH", "PADOS_RUNTIME_MODE", "PADOS_LOG_LEVEL"}
_PROBES = Path(__file__).resolve().parent / "probes"
SECRET_ENV_WORDS = ("PASSWORD", "TOKEN", "SECRET", "KEY", "COOKIE")


@dataclass(frozen=True)
class CommandSpec:
    command_id: str
    executable: str
    arguments: list[str]
    allowed_args: set[str]
    timeout: int
    risk_level: str


COMMANDS = {
    "python_version": CommandSpec(
        command_id="python_version",
        executable="python",
        arguments=["--version"],
        allowed_args=set(),
        timeout=15,
        risk_level="LOW",
    ),
    "ruff_check": CommandSpec(
        command_id="ruff_check",
        executable="python",
        arguments=["-m", "ruff", "check"],
        allowed_args={"target"},
        timeout=120,
        risk_level="LOW",
    ),
    # Emits a pados.capability-outcome.v1 document derived from the references it checked; isolated mode (-I)
    # keeps the project's own modules and PYTHON* variables out of the interpreter.
    "markdown_reference_check": CommandSpec(
        command_id="markdown_reference_check",
        executable="python",
        arguments=["-I", str(_PROBES / "markdown_references.py")],
        allowed_args=set(),
        timeout=60,
        risk_level="LOW",
    ),
    # ``ruff_check`` and ``pytest_targeted`` would run code of the project (its modules come first, ``conftest.py``) on
    # this computer, so ``unavailable`` refuses them. Their ids stay known: stored steps and approvals name them.
    "pytest_targeted": CommandSpec(
        command_id="pytest_targeted",
        executable="python",
        arguments=["-m", "pytest"],
        allowed_args={"target"},
        timeout=180,
        risk_level="LOW",
    ),
}


def _resolve_under(root: Path, candidate: Path) -> Path:
    root = root.resolve()
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise PermissionError("working directory outside allowed project root")
    return resolved


def _redact(value: str) -> str:
    try:
        assert_no_secret(value, field_name="process_output")
    except ValueError:
        return "[REDACTED]"
    return value


def unavailable(command_id: str) -> str | None:
    """Why the command does not run here, or None. What runs code of the project runs only in the sandbox, as the kind of
    work PROJECT_CHECK: its approval names the registered command and the commit, which these ids do not."""
    spec = COMMANDS.get(command_id)
    if spec is None or spec.arguments[:1] != ["-m"]:
        return None
    return ONLY_AS_PROJECT_CHECK if find_spec(spec.arguments[1]) is not None else TOOL_NOT_INSTALLED


def _kind_argv(invocation: CommandInvocation) -> list[str] | None:
    """A deterministic kind of ``pados.work_kinds``: the runner, the kind's command id and its job folder."""
    if kind_of_command(invocation.command_id) is None or invocation.job_folder is None or invocation.arguments:
        return None
    return [sys.executable, "-I", str(Path(runner.__file__).resolve()), invocation.command_id,
            str(invocation.job_folder.resolve())]


def build_argv(invocation: CommandInvocation, *, project_root: Path) -> list[str]:
    if any(ch in invocation.command_id for ch in [";", "&", "|", "`", "$("]):
        raise PermissionError("arbitrary shell command rejected")
    spec = COMMANDS.get(invocation.command_id)
    if spec is None:
        if (argv := _kind_argv(invocation)) is not None:
            return argv
        raise PermissionError("unknown command rejected")
    unknown = set(invocation.arguments) - spec.allowed_args
    if unknown:
        raise ValueError(f"argument schema validation failed: {sorted(unknown)}")
    executable = sys.executable if spec.executable == "python" else spec.executable
    argv = [executable, *spec.arguments]
    target = invocation.arguments.get("target")
    if target:
        if any(ch in target for ch in [";", "&", "|", "`", "$("]):
            raise PermissionError("argument injection rejected")
        target_path = _resolve_under(project_root, project_root / target)
        relative = target_path.relative_to(project_root).as_posix()
        # A path such as "--fix" would otherwise be parsed as an option by the tool.
        argv.append(f"./{relative}" if relative.startswith("-") else relative)
    return argv


def allowed_environment(env: dict[str, str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in env.items():
        if key not in SAFE_ENV:
            continue
        if any(word in key.upper() for word in SECRET_ENV_WORDS):
            continue
        result[key] = value
    return result


def _run(argv: list[str], *, cwd: Path, env: dict[str, str], timeout: float) -> subprocess.CompletedProcess[str]:
    """``subprocess.run``, and while somebody may cancel the step, one that ends the process when they do."""
    if not is_watched():
        return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, shell=False, check=False,
                              timeout=timeout)
    deadline = time.monotonic() + timeout
    with subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          shell=False) as process:
        while True:
            left = deadline - time.monotonic()
            try:
                stdout, stderr = process.communicate(timeout=max(0.01, min(POLL_SECONDS, left)))
                return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                reason = stop_reason()
                if reason is None and left > POLL_SECONDS:
                    continue
                process.kill()
                stdout, stderr = process.communicate()
                if reason is not None:
                    raise StepStopped(reason) from None
                raise subprocess.TimeoutExpired(argv, timeout, output=stdout, stderr=stderr) from None


def run_registered_command(invocation: CommandInvocation, *, project_root: Path) -> dict[str, object]:
    working_directory = _resolve_under(project_root, invocation.working_directory)
    argv = build_argv(invocation, project_root=project_root)
    if (missing := unavailable(invocation.command_id)) is not None:
        return {"status": "FAILED", "exit_code": None, "stdout": "", "stderr": "", "error_code": missing}
    env = allowed_environment(invocation.environment)
    process_env = {**os.environ, **env}
    for key in list(process_env):
        if any(word in key.upper() for word in SECRET_ENV_WORDS):
            process_env.pop(key, None)
    # OP-004: the command keeps its own timeout; a caller's remaining budget can only shorten it, and a spent budget
    # refuses before the process starts.
    try:
        timeout = capped_timeout(float(invocation.timeout_seconds))
    except DeadlineExceeded:
        return {"status": "TIMED_OUT", "exit_code": None, "stdout": "", "stderr": "",
                "error_code": PARENT_DEADLINE_EXCEEDED}
    try:
        completed = _run(argv, cwd=working_directory, env=process_env, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout if isinstance(exc.stdout, str) else ""
        stderr = exc.stderr if isinstance(exc.stderr, str) else ""
        return {
            "status": "TIMED_OUT",
            "exit_code": None,
            "stdout": _redact(stdout[:10_000]),
            "stderr": _redact(stderr[:10_000]),
            "error_code": ErrorCode.TIMED_OUT.value if timeout >= invocation.timeout_seconds
            else PARENT_DEADLINE_EXCEEDED,
        }
    return {
        "status": "SUCCEEDED" if completed.returncode == 0 else "FAILED",
        "exit_code": completed.returncode,
        "stdout": _redact(completed.stdout[:10_000]),
        "stderr": _redact(completed.stderr[:10_000]),
        "error_code": None if completed.returncode == 0 else ErrorCode.VALIDATION_FAILED.value,
    }
