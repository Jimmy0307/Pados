# SPDX-License-Identifier: AGPL-3.0-only
"""A PADOS that is killed from outside leaves no document worker, no engine and no check behind (Linux)."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import psutil
import pytest

from pados.execution.bounded_process import MIB, ProcessBudget, limits_token

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="on Windows closing the Job Object does it")

ROOT = Path(__file__).resolve().parents[2]
WORKER = """
import os, sys
from pados.execution.bounded_process import MIB, ProcessBudget, limits_token, run_bounded
budget = ProcessBudget(wall_seconds=600.0, cpu_seconds=30, memory_bytes=512 * MIB)
code = "from pados.execution.rlimit_exec import enter_limits; import sys, time; assert enter_limits(sys.argv[1:2]); time.sleep(600)"
run_bounded([sys.executable, "-I", "-B", "-c", code, limits_token(budget), sys.argv[1]], stdin=b"", env={}, budget=budget, self_limiting=True)
"""
ENGINE = """
import os, sys
from pados.execution.bounded_process import MIB, ProcessBudget, run_bounded
budget = ProcessBudget(wall_seconds=600.0, cpu_seconds=30, memory_bytes=512 * MIB)
run_bounded([os.path.realpath(sys.executable), "-I", "-c", "import time; time.sleep(600)", sys.argv[1]], stdin=b"", env={}, budget=budget)
"""
PDF = """
import sys
from dataclasses import replace
from pados.corpus import pdf_isolation as pdf
real = pdf.worker_command
code = "from pados.corpus._pdf_parse_worker import enter_limits; import sys, time; assert enter_limits(sys.argv[1:2]); time.sleep(600)"
pdf.worker_command = lambda budget: [sys.executable, "-I", "-B", "-c", code, real(budget)[-1], sys.argv[1]]
pdf.run_pdf_parse(b"%PDF-1.4", budget=replace(pdf.PDF_PARSE_BUDGET, wall_seconds=600.0))
"""
CHECK = """
import sys
from pathlib import Path
from pados.dev_factory.sandbox import Limits, Sandbox, SandboxUnavailable, linux
from pados.dev_factory.sandbox.toolchain import prepare
mark, folder, timeout, spare = sys.argv[1], Path(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
linux.SCOPE_SECONDS = linux.END_SECONDS = spare
with Sandbox("pados.test." + mark[:12], prepare(sys.executable, folder / "tools", project=()), folder / "scratch") as sandbox:
    try:
        sandbox.verify([])
    except SandboxUnavailable as exc:
        print("UNAVAILABLE", exc.code, flush=True); raise SystemExit(0)
    tree = folder / "exports" / "tree"
    sandbox.prepare_tree(tree)
    print("STARTS", flush=True)
    child = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(600)', sys.argv[1]], start_new_session=True); time.sleep(600)"
    sandbox.run([sandbox.toolchain.python, "-I", "-c", child, mark], tree, limits=Limits(), timeout=timeout)
"""


def test_a_worker_whose_pados_ended_before_it_could_ask_does_not_go_on() -> None:
    """The kernel tells only the end of a parent that still lives when the worker asks for it."""
    from pados.corpus import _pdf_parse_worker as pdf

    stated = limits_token(ProcessBudget())
    for module, given in (("pados.execution.rlimit_exec", stated), ("pados.corpus._pdf_parse_worker", pdf.encode_limits(512 * MIB, 5, 64))):
        code = f"import sys; from {module} import enter_limits; print(enter_limits(sys.argv[1:2]))"
        said = [subprocess.run([sys.executable, "-c", code, value], capture_output=True, text=True, check=True).stdout.strip()
                for value in (given, given.replace(f"parent={os.getpid()}", "parent=1"))]
        assert said == ["True", "False"], module


def _marked(mark: str, parent: int) -> list[int]:
    found = []
    for item in psutil.process_iter():
        try:
            if item.pid != parent and mark in item.cmdline() and item.status() != psutil.STATUS_ZOMBIE:
                found.append(item.pid)
        except psutil.Error:
            continue
    return found


def _until(true: Callable[[], bool], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while not true():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _clean(mark: str, parent: subprocess.Popen[str]) -> None:
    for pid in [*_marked(mark, parent.pid), parent.pid]:
        try:
            psutil.Process(pid).kill()
        except psutil.Error:
            continue
    parent.communicate()


@pytest.mark.parametrize("code", [WORKER, ENGINE, PDF], ids=["worker", "engine", "pdf"])
def test_a_document_worker_ends_with_a_killed_pados(code: str) -> None:
    mark = uuid4().hex
    parent = subprocess.Popen([sys.executable, "-c", code, mark], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    try:
        assert _until(lambda: bool(_marked(mark, parent.pid)), 30)
        time.sleep(2)  # past its first steps, in which it sets its limits
        assert _marked(mark, parent.pid) and parent.poll() is None
        parent.send_signal(signal.SIGKILL)
        assert _until(lambda: not _marked(mark, parent.pid), 5)
    finally:
        _clean(mark, parent)


@pytest.mark.parametrize(("how", "timeout", "spare", "within"), [("SIGKILL", 600.0, 20.0, 5.0), ("SIGSTOP", 5.0, 5.0, 30.0)],
                         ids=["killed", "only-frozen"])
def test_a_check_ends_without_the_pados_that_started_it(how: str, timeout: float, spare: float, within: float, tmp_path: Path) -> None:
    """Killed: at once. Frozen, so that it is there but enforces nothing: systemd ends the scope after the limit."""
    mark = uuid4().hex
    parent = subprocess.Popen([sys.executable, "-c", CHECK, mark, str(tmp_path), str(timeout), str(spare)], cwd=ROOT,
                              stdout=subprocess.PIPE, text=True)
    try:
        assert parent.stdout is not None
        said = parent.stdout.readline()
        if said.startswith("UNAVAILABLE"):
            pytest.skip(f"this Linux host cannot provide the sandbox: {said}")
        inside = 4  # process 1 of the check, the program it left behind, and what waits for them outside
        assert _until(lambda: len(_marked(mark, parent.pid)) >= 2, 20) and len(_marked(mark, parent.pid)) <= inside
        parent.send_signal(getattr(signal, how))
        assert _until(lambda: not _marked(mark, parent.pid), within)
    finally:
        _clean(mark, parent)
