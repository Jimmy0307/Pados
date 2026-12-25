# SPDX-License-Identifier: AGPL-3.0-only
"""Which PADOS a live flow runs: this checkout, or an installed one that scripts/dogfood/scenarios.py names.

Without ``E2E_PROGRAM`` nothing changes: the flows run the source of this checkout. With it, scenarios.py has started the flow with
the Python of the installation, so that ``sys.executable`` and ``import pados`` are the installed ones:

  E2E_PROGRAM   the ``app`` folder of the installed version (source, migrations, pages)
  E2E_WORK      an empty folder of this flow: the current folder of its commands, never the program folder
  E2E_HOME      optional: an installation that exists. The flow uses its database and data, and starts and stops it with
  E2E_LAUNCHER  the ``pados`` command of the installation (its ``pados.js``)

The names have no ``PADOS_`` prefix: the flows remove those from what they start.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Installation:
    program: Path
    work: Path
    home: Path | None = None
    launcher: Path | None = None

    @property
    def shared(self) -> bool:
        """Whether the flow uses the one installation that `pados up` starts, with its database."""
        return self.home is not None


def named_by(environ: Mapping[str, str]) -> Installation | None:
    if not environ.get("E2E_PROGRAM"):
        return None
    home, launcher = environ.get("E2E_HOME"), environ.get("E2E_LAUNCHER")
    if bool(home) != bool(launcher):
        raise RuntimeError("E2E_HOME and E2E_LAUNCHER belong together")
    return Installation(Path(environ["E2E_PROGRAM"]), Path(environ["E2E_WORK"]), Path(home) if home else None,
                        Path(launcher) if launcher else None)


def origin(installation: Installation) -> dict[str, Any]:
    """Where this process has PADOS from. ``installed`` is false when any of it came from somewhere else."""
    import pados

    source = Path(str(pados.__file__)).resolve()
    return {"installed": source.is_relative_to(installation.program.resolve()), "version": pados.__version__,
            "started_with": "pados up" if installation.shared else "python -m pados.install serve",
            "pages": "THE_INSTALLED_FILES_AT_THE_ADDRESS_OF_PADOS"}


class SharedServer:
    """The server of an installation that exists, started by ``pados up`` as its owner does. It has what the flows use of a process."""

    def __init__(self, installation: Installation, out: Path, name: str) -> None:
        assert installation.home is not None and installation.launcher is not None
        self.home, self.launcher, self.out, self.name = installation.home, installation.launcher, out, name
        started = self.pados("up", "--json")
        (out / f"{name}.log").write_text(f"exit={started.returncode}\n{started.stdout}\n{started.stderr}", encoding="utf-8")
        if started.returncode != 0:
            raise RuntimeError(f"pados up ended with {started.returncode}; see {name}.log")
        said = self.pados("status", "--json")
        try:
            running = json.loads(said.stdout)
            self.pid, self.address = int(running["pid"]), str(running["endpoint"])
        except (ValueError, KeyError) as error:
            raise RuntimeError(f"pados status gave no address: {said.stdout[-200:]}{said.stderr[-200:]}") from error

    def expect(self, port: int) -> None:
        """PADOS may take another port than the configured one when that is in use. A flow must not then talk to somebody else's server."""
        if self.address != f"http://127.0.0.1:{port}":
            self.stop()
            raise RuntimeError(f"PADOS runs at {self.address}, and this flow was prepared for port {port}")

    def pados(self, *words: str) -> subprocess.CompletedProcess[str]:
        env = {key: value for key, value in os.environ.items() if not key.startswith(("PADOS_", "PYTHON", "E2E_"))}
        return subprocess.run(["node", str(self.launcher), *words], cwd=self.home.parent, env={**env, "PADOS_HOME": str(self.home)},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)

    def kill(self) -> None:
        import psutil

        with contextlib.suppress(psutil.NoSuchProcess):
            psutil.Process(self.pid).kill()

    def wait(self, timeout: float | None = None) -> int:
        import psutil

        with contextlib.suppress(psutil.NoSuchProcess):
            psutil.Process(self.pid).wait(timeout)
        return 0

    def stop(self) -> None:
        ended = self.pados("down", "--json")
        for path in (self.home / "logs").glob("*.log"):  # what the server wrote is searched for secrets, too
            with contextlib.suppress(OSError):
                shutil.copyfile(path, self.out / f"serve_shared_{path.name}")
        if ended.returncode != 0:
            raise RuntimeError(f"pados down ended with {ended.returncode}: {ended.stderr[-300:]}")


def configure(home: Path, values: Mapping[str, str]) -> None:
    """The operator edits ``config/pados.env``, as the guides say. The next start of the server reads it."""
    path = home / "config" / "pados.env"
    kept = [line for line in path.read_text(encoding="utf-8").splitlines() if line.split("=", 1)[0] not in values]
    path.write_text("\n".join([*kept, *(f"{key}={value}" for key, value in values.items())]) + "\n", encoding="utf-8")


def shared_environment(installation: Installation) -> dict[str, str]:
    """What a command of the installation sees: its own configuration file, and no setting of this process."""
    from pados.install.envfile import bootstrap

    assert installation.home is not None
    env = {key: value for key, value in os.environ.items() if not key.startswith("PADOS_")}
    bootstrap(installation.home, env)
    return env
