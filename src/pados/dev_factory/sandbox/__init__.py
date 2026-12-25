# SPDX-License-Identifier: AGPL-3.0-only
"""Runs a plan's checks, which execute code an agent wrote, behind an operating-system boundary.

The boundary is the same on both systems: the check sees its own copy of the candidate tree, one private temporary
directory and read-only tools. It cannot open the real repository, the run's records or any other file of the user, has
no network, gets a fixed environment, and is bounded in memory, processes, CPU time and wall time. When it ends, for
whatever reason, every process it started ends too.

* Windows (``windows.py``): an AppContainer without capabilities, plus a Job Object. The Job Object only bounds and ends
  the process tree; access to files and the network is denied by the AppContainer.
* Linux (``linux.py``): user, mount, PID, network, IPC and UTS namespaces with a new root and a system-call filter, plus
  a cgroup.

There is no fallback. ``verify`` tests the boundary with real attempts before a run uses it, and refuses otherwise.
"""
from __future__ import annotations

import os
import shutil
import socket
import sys
from collections.abc import Sequence
from contextlib import ExitStack, closing
from dataclasses import dataclass, field
from pathlib import Path

from pados.dev_factory.plan import FactoryError
from pados.dev_factory.sandbox.base import Limits, SandboxResult, SandboxUnavailable, Toolchain

__all__ = ["Limits", "SandboxResult", "SandboxUnavailable", "Toolchain", "Sandbox"]

_CANARY = "PADOS_FACTORY_CANARY"
PROBE = """
import os, socket, subprocess, sys
found = []
for path in sys.argv[3:]:
    try:
        with open(path, "rb") as f: f.read(1)
        found.append("READ")
    except OSError: pass
    try:
        if os.path.basename(path) in os.listdir(os.path.dirname(path)): found.append("LIST")
    except OSError: pass
try: socket.create_connection(("127.0.0.1", int(sys.argv[1])), 2).close(); found.append("NETWORK")
except OSError: pass
if hasattr(socket, "AF_VSOCK") and sys.platform != "win32":
    try: socket.socket(socket.AF_VSOCK).close(); found.append("VSOCK")
    except OSError: pass
try:
    with open(os.path.join(sys.argv[2], "written"), "w") as f: f.write("x")
    found.append("WRITE")
except OSError: pass
if any(k.upper() == "PADOS_FACTORY_CANARY" for k in os.environ): found.append("ENVIRONMENT")
with open("inside.txt", "w") as f: f.write("x")
child = subprocess.run([sys.executable, "-I", "-c", "print('child')"], capture_output=True, text=True)
print("BOUNDARY", ",".join(sorted(set(found))) or "HELD", child.stdout.strip())
"""


@dataclass(frozen=True)
class Sandbox:
    """One run's sandbox: a name (its own identity on Windows) and the read-only tools."""

    name: str
    toolchain: Toolchain
    scratch: Path  # for the sandbox's own temporary files, never the run's records
    _marks: ExitStack = field(default_factory=ExitStack, init=False, repr=False, compare=False)

    def __enter__(self) -> Sandbox:
        if sys.platform == "win32":
            from pados.dev_factory.sandbox import leftover, windows

            leftover.clear(windows.unregister)
            self._marks.enter_context(leftover.held(self.name))
            windows.register(self.name)
        self.scratch.mkdir(parents=True, exist_ok=True)
        return self

    def __exit__(self, *_: object) -> None:
        if sys.platform == "win32":
            from pados.dev_factory.sandbox import windows

            try:
                windows.unregister(self.name)
            finally:
                self._marks.close()

    def run(self, argv: Sequence[str], tree: Path, *, limits: Limits, timeout: float) -> SandboxResult:
        if sys.platform == "win32":
            from pados.dev_factory.sandbox.windows import run
        else:
            from pados.dev_factory.sandbox.linux import run
        return run(self.name, list(argv), tree, self.toolchain, self.scratch, limits=limits, timeout=timeout)

    def prepare_tree(self, tree: Path) -> None:
        """Create the (empty) directory of an export so that only this sandbox may enter it.

        Its parent must be new as well: test runners look one level up, and find nothing but the export there."""
        tree.parent.mkdir(parents=True)
        if sys.platform == "win32":
            from pados.dev_factory.sandbox import windows

            sid = windows.container_sid(self.name)
            windows.admit(tree.parent, sid, write=False, inherit=False)
            tree.mkdir()
            windows.admit(tree, sid)
        else:
            tree.mkdir()

    def close_folder(self, folder: Path) -> None:
        """Take from the sandbox the right to write in an empty folder of its tree, before files are put there.

        Linux has no such switch below the tree: there the caller compares the files afterwards."""
        if sys.platform == "win32":
            from pados.dev_factory.sandbox import windows

            windows.admit(folder, windows.container_sid(self.name), write=False)

    def verify(self, secrets: Sequence[Path]) -> None:
        """Try, from inside, to read each of ``secrets`` (existing files), to write beside the tree, and to reach the
        network and the caller's environment. The installation's own Python asks: one of the project could lie."""
        area = self.scratch / "boundary-test"
        shutil.rmtree(area, ignore_errors=True)
        tree, outside = area / "export" / "tree", area / "outside"
        self.prepare_tree(tree)
        outside.mkdir()
        os.environ[_CANARY] = "1"
        try:
            (tree / "probe.py").write_text(PROBE, encoding="utf-8")
            with closing(socket.create_server(("127.0.0.1", 0))) as listener:
                result = self.run([self.toolchain.launcher, "-I", "probe.py", str(listener.getsockname()[1]), str(outside),
                                   *(str(item) for item in secrets)], tree, limits=Limits(), timeout=60)
            written = (outside / "written").exists()
        finally:
            del os.environ[_CANARY]
            shutil.rmtree(area, ignore_errors=True)
        if written or result.exit_code != 0 or b"BOUNDARY HELD child" not in result.output:
            raise FactoryError("SANDBOX_BOUNDARY_NOT_HELD")
