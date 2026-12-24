# SPDX-License-Identifier: AGPL-3.0-only
"""What is using this machine, and which of it may be paused. Reading only: nothing here changes a process."""
from __future__ import annotations

import ntpath
import os
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

import psutil  # type: ignore[import-untyped]

from pados.exclusive_inference.config import program_key, protected_name
from pados.local_intelligence.benchmark import gpu_compute_apps
from pados.local_intelligence.probes import CommandNotFound, CommandTimedOut, run_command
from pados.runtime_plane.process_start import start_or_none

AI_RUNTIMES = frozenset({"ollama.exe", "ollama", "ollama_llama_server.exe", "ollama app.exe", "llama-server.exe",
                         "llama-server", "lm studio.exe", "koboldcpp.exe", "vllm", "text-generation-server"})
_MIB = 2**20


@dataclass(frozen=True)
class ProcessFact:
    """One process, identified by pid AND creation time (a pid alone can be reused)."""

    pid: int
    created: float
    name: str
    executable: str | None
    rss_mib: int
    uses_gpu: bool
    ai_runtime: bool
    protection: str | None  # why it is never paused; None only for a program that MAY be permitted


@dataclass(frozen=True)
class Resources:
    ram_total_mib: int
    ram_available_mib: int
    vram_total_mib: int | None
    vram_used_mib: int | None
    gpu_utilization_percent: int | None

    @property
    def vram_free_mib(self) -> int | None:
        return None if self.vram_total_mib is None or self.vram_used_mib is None \
            else self.vram_total_mib - self.vram_used_mib

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "vram_free_mib": self.vram_free_mib}


def listens(process: psutil.Process, port: int) -> bool:
    """Whether this program, or one it started, is the one that answers on 127.0.0.1 at ``port``."""
    try:
        return any(item.status == psutil.CONN_LISTEN and tuple(item.laddr) == ("127.0.0.1", port)
                   for one in (process, *process.children(recursive=True)) for item in one.net_connections("tcp"))
    except psutil.Error:
        return False


def resources() -> Resources:
    memory = psutil.virtual_memory()
    vram: tuple[int | None, int | None, int | None] = (None, None, None)
    try:
        result = run_command(("nvidia-smi", "--query-gpu=memory.total,memory.used,utilization.gpu",
                              "--format=csv,noheader,nounits"), 5)
        if result.returncode == 0:
            cells = [cell.strip() for cell in result.stdout.decode("utf-8", "replace").splitlines()[0].split(",")]
            numbers = [int(cell) if cell.isdigit() else None for cell in cells]
            if len(numbers) == 3:
                vram = (numbers[0], numbers[1], numbers[2])
    except (CommandNotFound, CommandTimedOut, IndexError):
        pass  # no NVIDIA device or tool: the VRAM figures stay unknown, never zero
    return Resources(memory.total // _MIB, memory.available // _MIB, *vram)


def _own_family() -> frozenset[int]:
    """This process, everything it runs under and everything it started."""
    me = psutil.Process()
    family = {me.pid}
    for relation in (me.parents, lambda: me.children(recursive=True)):
        try:
            family |= {process.pid for process in relation()}
        except psutil.Error:
            continue
    return frozenset(family)


def protection(facts: Mapping[str, Any], *, family: frozenset[int], user: str | None,
               environment: Mapping[str, str] | None = None) -> str | None:
    """Why this process is never paused. Anything that cannot be identified is protected."""
    env = os.environ if environment is None else environment
    name, executable = str(facts.get("name") or "").lower(), facts.get("exe")
    if int(facts["pid"]) <= 4 or protected_name(name):
        return "PROTECTED_PROGRAM"
    if int(facts["pid"]) in family:
        return "PADOS_OWN_PROCESS"
    if not executable or not facts.get("create_time"):
        return "UNIDENTIFIED"
    if not user or facts.get("username") != user:
        return "OTHER_ACCOUNT"
    root = env.get("SYSTEMROOT")
    if root and program_key(str(executable)).startswith(program_key(root) + ntpath.sep):
        return "OPERATING_SYSTEM"
    return None


def processes() -> tuple[ProcessFact, ...]:
    apps, family = gpu_compute_apps() or {}, _own_family()
    try:
        user = psutil.Process().username()
    except psutil.Error:
        user = None  # then every process counts as another account's
    found = []
    for process in psutil.process_iter(["pid", "name", "exe", "username", "memory_info"]):
        facts = {**process.info, "create_time": start_or_none(process)}
        name, memory = str(facts.get("name") or ""), facts.get("memory_info")
        found.append(ProcessFact(
            pid=int(facts["pid"]), created=float(facts.get("create_time") or 0.0), name=name,
            executable=facts.get("exe") or None, rss_mib=(memory.rss // _MIB) if memory else 0,
            uses_gpu=int(facts["pid"]) in apps, ai_runtime=name.lower() in AI_RUNTIMES,
            protection=protection(facts, family=family, user=user)))
    return tuple(found)


def competitors(facts: Iterable[ProcessFact], *, min_rss_mib: int = 300) -> tuple[ProcessFact, ...]:
    """What competes with a model for GPU or memory, largest first."""
    return tuple(sorted((fact for fact in facts if fact.uses_gpu or fact.ai_runtime or fact.rss_mib >= min_rss_mib),
                        key=lambda fact: (-fact.rss_mib, fact.pid)))


def permitted(facts: Iterable[ProcessFact], suspend: Iterable[str]) -> tuple[ProcessFact, ...]:
    """The processes the operator's list allows to pause: exact executable path, and not protected."""
    allowed = {program_key(path) for path in suspend}
    return tuple(sorted((fact for fact in facts if fact.protection is None and fact.executable
                         and program_key(fact.executable) in allowed), key=lambda fact: fact.pid))
