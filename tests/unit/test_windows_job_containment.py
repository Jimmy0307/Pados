# SPDX-License-Identifier: AGPL-3.0-only
"""R19-3: the Windows Job Object runner enforces every bound in the kernel, before the child's first instruction."""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

from pados.execution import windows_job
from pados.execution.windows_job import ContainedFailure, ContainedRun, JobLimits, run_contained

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Objects")
MIB = 1024 * 1024
LIMITS = JobLimits(memory_bytes=512 * MIB, cpu_seconds=30)


def _python(code: str, *, stdin: bytes = b"", limits: JobLimits = LIMITS, wall: float = 30.0,
            out: int = MIB, err: int = 64 * 1024) -> ContainedRun:
    argv, env = windows_job.interpreter_command([sys.executable, "-I", "-B", "-c", code], {})
    return run_contained(argv, stdin=stdin, env=env, limits=limits, wall_seconds=wall, max_stdout_bytes=out,
                         max_stderr_bytes=err)


def test_a_contained_child_echoes_stdin_and_sees_the_environment_of_the_venv() -> None:
    run = _python("import sys, pypdf; sys.stdout.buffer.write(sys.stdin.buffer.read()[::-1])", stdin=b"abc" * 90_000)
    assert (run.failure, run.returncode, run.stdout) == (None, 0, b"cba" * 90_000)


def test_the_child_can_confirm_its_own_containment_and_an_uncontained_process_cannot() -> None:
    check = ("import sys; from pados.execution.windows_job import JobLimits, self_contained; "
             "sys.stdout.write(str(self_contained(JobLimits({}, {}))))")
    assert _python(check.format(512 * MIB, 30)).stdout == b"True"
    assert _python(check.format(511 * MIB, 30)).stdout == b"False"  # a looser job than promised is refused
    assert _python(check.format(512 * MIB, 29)).stdout == b"False"
    assert windows_job.self_contained(LIMITS) is False


def test_memory_is_capped_by_the_kernel() -> None:
    code = ("import sys\ntry:\n    x = bytearray(600 * 1024 * 1024)\n"
            "except MemoryError:\n    sys.exit(3)\n")
    assert _python(code).returncode == 3


def test_cpu_time_is_capped_by_the_kernel() -> None:
    started = time.monotonic()
    run = _python("while True: pass", limits=JobLimits(512 * MIB, 1), wall=25.0)
    assert run.failure is ContainedFailure.RESOURCE_LIMIT
    assert time.monotonic() - started < 20


def test_the_child_can_start_no_process() -> None:
    code = ("import subprocess, sys\ntry:\n    subprocess.run([sys._base_executable, '-c', 'pass'], check=True)\n"
            "except (OSError, subprocess.SubprocessError):\n    sys.exit(7)\n")
    assert _python(code).returncode == 7


def test_the_child_cannot_write_where_the_user_can(tmp_path: Path) -> None:
    target, existing = tmp_path / "new.txt", tmp_path / "existing.txt"
    existing.write_text("original", encoding="utf-8")
    code = (f"import sys\nfor p in ({str(target)!r}, {str(existing)!r}):\n    try:\n        open(p, 'w').write('x')\n"
            "    except PermissionError:\n        continue\n    sys.exit(9)\n")
    assert _python(code).returncode == 0
    assert not target.exists() and existing.read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize(("code", "failure"), [
    ("import time; time.sleep(60)", ContainedFailure.TIMEOUT),
    ("import sys, time; sys.stdout.close(); sys.stderr.close(); time.sleep(60)", ContainedFailure.TIMEOUT),
    ("import sys\nwhile True: sys.stdout.buffer.write(b'x' * 65536)", ContainedFailure.STDOUT_LIMIT),
    ("import sys\nwhile True: sys.stderr.write('x' * 65536)", ContainedFailure.STDERR_LIMIT),
])
def test_overruns_kill_the_child_and_leave_nothing(code: str, failure: ContainedFailure) -> None:
    before = {child.pid for child in psutil.Process().children(recursive=True)}
    threads = threading.active_count()
    started = time.monotonic()
    assert _python(code, wall=3.0).failure is failure
    assert time.monotonic() - started < 10
    assert {child.pid for child in psutil.Process().children(recursive=True)} <= before
    assert threading.active_count() <= threads


def test_a_refused_containment_step_means_the_child_never_ran(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "ran"

    def refuse(self: object, rid: int) -> None:
        raise windows_job.ContainmentError("INTEGRITY_REFUSED")

    monkeypatch.setattr(windows_job._Token, "lower_integrity", refuse)
    run = _python(f"open({str(marker)!r}, 'w').close()")
    assert run.failure is ContainedFailure.ISOLATION_UNAVAILABLE and not marker.exists()


def test_a_missing_program_is_a_closed_failure() -> None:
    run = run_contained([r"C:\does\not\exist.exe"], stdin=b"", env={}, limits=LIMITS, wall_seconds=5,
                        max_stdout_bytes=10, max_stderr_bytes=10)
    assert run.failure is ContainedFailure.START_FAILED


def test_only_systemroot_is_added_to_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PADOS_DB_PASSWORD", "synthetic-value")
    run = _python("import os; print(sorted(os.environ))")
    assert run.stdout.decode().strip() == "['SYSTEMROOT']" and os.environ["SYSTEMROOT"]
