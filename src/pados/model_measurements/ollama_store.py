# SPDX-License-Identifier: AGPL-3.0-only
"""The folder where the Ollama that runs on this computer keeps a model, when the settings of PADOS do not name it.

Ollama is often started with its own ``OLLAMA_MODELS``, which PADOS does not inherit, and the page takes no folder from a
browser. So the environment of the running Ollama programs of the same account is read. Nothing rests on the answer: the
measurement accepts a stored manifest only if its SHA-256 is the digest that the runtime itself reports.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import psutil  # type: ignore[import-untyped]

from pados.local_intelligence.benchmark import BenchmarkRefused
from pados.local_intelligence.measurement import MeasurementTarget, holds_manifest, ollama_models_dir, reported_digest


def _on_this_computer(named: str) -> bool:
    """Decided by the text alone: only looking at a network address would already sign in to another computer."""
    plain = named.replace("/", "\\")
    return bool(named) and "\x00" not in named and not plain.startswith(("\\\\", "\\??")) and Path(named).is_absolute()


def running_folders() -> Iterator[Path]:
    for process in psutil.process_iter(["name"]):
        if "ollama" not in (process.info.get("name") or "").lower():
            continue
        try:
            named = process.environ().get("OLLAMA_MODELS", "")
        except (psutil.Error, OSError):  # another account's, or it ended
            continue
        if _on_this_computer(named):
            yield Path(named)


def models_folder(model: str, digest: str, folders: Callable[[], Iterator[Path]] | None = None) -> Path | None:
    """The folder with the manifest that Ollama reports; another folder may hold an older model of the same name. None: the
    usual one, also when no folder has it, so that the measurement names the reason."""
    try:
        if holds_manifest(ollama_models_dir(None), model, digest):
            return None
        return next((folder for folder in (folders or running_folders)() if holds_manifest(folder, model, digest)), None)
    except (BenchmarkRefused, OSError):
        return None


def with_folder(target: MeasurementTarget) -> MeasurementTarget:
    if target.endpoint.runtime_type != "ollama":
        return target
    digest = reported_digest(target)
    return target if digest is None else replace(target, models_dir=models_folder(target.model, digest))
