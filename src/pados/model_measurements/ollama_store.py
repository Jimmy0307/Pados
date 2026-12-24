# SPDX-License-Identifier: AGPL-3.0-only
"""The folder where the Ollama that runs on this computer keeps a model, when the settings of PADOS do not name it.

Ollama is often started with its own ``OLLAMA_MODELS``, which PADOS does not inherit, and the page takes no folder from a
browser. So the environment of the running Ollama programs of the same account is read. Nothing rests on the answer: the
measurement accepts a stored manifest only if its SHA-256 is the digest that the runtime itself reports.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import psutil  # type: ignore[import-untyped]

from pados.local_intelligence.benchmark import BenchmarkRefused
from pados.local_intelligence.measurement import has_manifest, ollama_models_dir


def running_folders() -> Iterator[Path]:
    for process in psutil.process_iter(["name"]):
        if "ollama" not in (process.info.get("name") or "").lower():
            continue
        try:
            named = process.environ().get("OLLAMA_MODELS", "")
        except (psutil.Error, OSError):  # another account's, or it ended
            continue
        if named and "\x00" not in named and Path(named).is_absolute():
            yield Path(named)


def models_folder(model: str, folders: Callable[[], Iterator[Path]] = running_folders) -> Path | None:
    """None: the usual one, also when no folder has the model, so that the measurement names the reason."""
    try:
        if has_manifest(ollama_models_dir(None), model):
            return None
        return next((folder for folder in folders() if has_manifest(folder, model)), None)
    except (BenchmarkRefused, OSError):
        return None
