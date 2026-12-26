# SPDX-License-Identifier: AGPL-3.0-only
"""Where the model of an exclusive session runs: on the graphics card, partly, or on the processor only.

Before the start the server program is asked which devices it has (``--list-devices``; no model is loaded). A server that
answers "none" although its own folder holds a CUDA part, as Ollama's does, is shown that part and asked again. Only
folders named ``cuda_v<number>`` directly in the folder of the program itself are tried, and only when asking again shows
a device is the part used. After the load the server's own log says how many layers and how much memory went where.
"""
from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from pados.connectivity.storage import atomic_write_json, read_json
from pados.exclusive_inference.server_program import ask_program
from pados.local_intelligence.memory_phase import CARD, PROCESSOR, SESSION, STEADY_MIB, ModelMemory

ON_CARD, PARTLY, PROCESSOR_ONLY, UNKNOWN = "ON_CARD", "PARTLY", "PROCESSOR_ONLY", "UNKNOWN"
# Why it is there.
AS_REPORTED, NO_DEVICE, NOT_WANTED, NOT_USED, NOT_ALL_FITS, NOT_SAID = (
    "SERVER_REPORTED", "SERVER_HAS_NO_DEVICE", "NO_LAYERS_WANTED", "SERVER_DID_NOT_USE_THE_CARD", "NOT_ALL_ON_THE_CARD",
    "SERVER_DID_NOT_SAY")
DRIVER_MIB = 1024
DEVICES_FILE = "devices.json"
_ASK_SECONDS = 30
_DEVICE = re.compile(r"^\s+([A-Za-z]+\d*): (.{1,120}) \((\d+) MiB, (\d+) MiB free\)\s*$")
# A whole line of the server: perhaps the time and the level, then the part of the program that speaks. The name of the
# model, which is anybody's text, is printed in lines of other parts.
_HEAD = r"^(?:[\d.]{1,20} )?(?:[A-Z] )?"
_LAYERS = re.compile(_HEAD + r"(?:llm_)?load_tensors:\s+offloaded (\d{1,5})/(\d{1,5}) layers to GPU\s*$")
_BUFFER = re.compile(_HEAD + r"\w{1,40}:\s+([A-Za-z][\w.-]{0,40})\s+(model|KV|RS|compute|output) buffer size\s*=\s*"
                     r"(\d{1,8}(?:\.\d+)?) MiB\s*$")
# The load is over. What a server prints after this, the chat template for example, is text of the model.
_LOADED = re.compile(_HEAD + r"srv\s+(?:load_model|init): initializing(?: slots)?, n_slots = \d")
_CUDA = re.compile(r"^cuda_v(\d{1,3})$")
_LIBRARY = "ggml-cuda.dll" if os.name == "nt" else "libggml-cuda.so"
_SEARCH = "PATH" if os.name == "nt" else "LD_LIBRARY_PATH"


@dataclass(frozen=True)
class Devices:
    """What the server program answered. ``names`` is None when it could not be asked, and that is not "none"."""

    names: tuple[str, ...] | None
    extra: Mapping[str, str] = field(default_factory=dict)  # what the server needs to find them
    part: str | None = None  # the folder in the program's own folder that was added

    def as_dict(self) -> dict[str, Any]:
        return {"names": None if self.names is None else list(self.names), "part": self.part}


Run = Callable[..., "subprocess.CompletedProcess[bytes]"]


def _ask(executable: Path, env: Mapping[str, str], run: Run) -> tuple[str, ...] | None:
    try:
        done = run([str(executable), "--list-devices"], env=dict(env), timeout=_ASK_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    text = (done.stdout or b"").decode("utf-8", "replace")
    head, found, listed = text.partition("Available devices:")
    if done.returncode != 0 or not found:
        return None
    return tuple(f"{item[1]}: {item[2]}" for line in listed.splitlines() if (item := _DEVICE.match(line)))


def _own_parts(folder: Path) -> list[Path]:
    """The CUDA parts in the program's own folder, the newest first. A link that leads elsewhere is not one of them."""
    try:
        found = [(int(name[1]), item) for item in folder.iterdir()
                 if (name := _CUDA.match(item.name)) and (item / _LIBRARY).is_file()
                 and (item / _LIBRARY).resolve().parent == folder.resolve() / item.name]
    except OSError:
        return []
    return [item for _, item in sorted(found, key=lambda pair: -pair[0])]


def ask_devices(executable: Path, env: Mapping[str, str], run: Run = ask_program) -> Devices:
    names = _ask(executable, env, run)
    if names != ():
        return Devices(names)
    for part in _own_parts(executable.parent):
        search = next((value for key, value in env.items() if key.upper() == _SEARCH), "")
        extra = {"GGML_BACKEND_PATH": str(part / _LIBRARY),
                 _SEARCH: os.pathsep.join(item for item in (str(part), str(executable.parent), search) if item)}
        if found := _ask(executable, with_extra(env, extra), run):
            return Devices(found, extra, part.name)
    return Devices(())


def with_extra(env: Mapping[str, str], extra: Mapping[str, str]) -> dict[str, str]:
    """``extra`` over ``env``; Windows does not tell ``Path`` from ``PATH``, a dictionary does."""
    names = {key.upper() for key in extra}
    return {**{key: value for key, value in env.items() if key.upper() not in names}, **extra}


def _stamp(executable: Path) -> list[int]:
    seen = executable.stat()
    return [seen.st_size, seen.st_mtime_ns]


def remember(directory: Path, executable: Path, found: Devices) -> None:
    """For the page, which never starts a program: what this server answered when a person asked at the terminal."""
    if found.names is not None:
        atomic_write_json(directory / DEVICES_FILE, {"executable": str(executable), "stamp": _stamp(executable), **found.as_dict()})


def remembered(directory: Path, executable: Path) -> Devices:
    """The last answer of exactly this program file, or "not asked"."""
    try:
        item = dict(read_json(directory / DEVICES_FILE) or {})
        if item["executable"] == str(executable) and item["stamp"] == _stamp(executable):
            return Devices(tuple(str(name)[:200] for name in item["names"][:16]), part=item["part"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return Devices(None)


def log_detail(executable: Path, env: Mapping[str, str], run: Run = ask_program) -> dict[str, str]:
    """Newer servers say where the layers went only at log level 4. In older ones that level writes down the questions
    of people, so it is asked for only where the program's own help calls level 4 "trace" and level 5 "debug"."""
    try:
        done = run([str(executable), "--help"], env=dict(env), timeout=_ASK_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return {}
    text = (done.stdout or b"").decode("utf-8", "replace")
    known = re.search(r"- 4: trace", text) and re.search(r"- 5: debug", text) and "LLAMA_ARG_LOG_VERBOSITY" in text
    return {"LLAMA_ARG_LOG_VERBOSITY": "4"} if known else {}


@dataclass(frozen=True)
class Placement:
    place: str
    reason: str
    layers_on_card: int | None = None
    layers: int | None = None
    card_mib: int | None = None  # as the server reports it: weights, window and working memory on the card
    host_mib: int | None = None  # the same outside the card
    card_growth_mib: int | None = None  # the whole card after the load less before it; other programs can be in it
    projector_mib: int = 0  # the file for pictures, which the server leaves out of its figures

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def read_placement(item: Any) -> Placement | None:
    """From a session record. Records of older versions have none."""
    if not isinstance(item, dict):
        return None
    try:
        return Placement(**item)
    except TypeError:
        return None


def own_memory(found: Placement | None, context: int) -> ModelMemory:
    """What the session knows about the memory of its own model, for a measurement."""
    if found is None or found.place == UNKNOWN or found.card_mib is None or found.host_mib is None:
        return ModelMemory(context, refusal="GPU_MEMORY_NOT_ATTRIBUTABLE")
    total = found.card_mib + found.host_mib + found.projector_mib
    if found.place == PROCESSOR_ONLY:
        return ModelMemory(context, PROCESSOR, reported_mib=total)
    if found.card_growth_mib is None:
        return ModelMemory(context, refusal="GPU_MEMORY_NOT_MEASURED")
    own = found.card_mib + found.projector_mib
    # The driver itself needs some memory per program. More than that is somebody else, and the upper end is used.
    extra = found.card_growth_mib - own
    if extra < -STEADY_MIB:  # others gave memory back during the load, so the growth is not of this model
        return ModelMemory(context, CARD, spread_mib=-extra, reported_mib=total, reported_card_mib=own,
                           refusal="GPU_MEMORY_BASE_MOVED")
    moved = extra if extra > DRIVER_MIB else 0
    return ModelMemory(context, CARD, SESSION, max(own, found.card_growth_mib), moved, total, own, partly=found.place == PARTLY)


class LoadLog:
    """Reads the lines that a llama.cpp server prints while it loads. Everything else goes past unread."""

    def __init__(self) -> None:
        self._layers: tuple[int, int] | None = None
        self._buffers: dict[bool, dict[str, float]] = {True: {}, False: {}}
        self._over = self._doubt = False

    def line(self, text: str) -> None:
        if self._over:
            # The true server is silent about memory now. Either this line is of the model, or the end was: believe none.
            self._doubt = self._doubt or bool(_LAYERS.search(text) or _BUFFER.search(text))
        elif "n_slots" in text and _LOADED.search(text):
            self._over = True
        elif "layers to GPU" in text and (found := _LAYERS.search(text)):
            self._layers = int(found[1]), int(found[2])
            self._buffers = {True: {}, False: {}}  # a trial run before the real load prints sizes too
        elif "buffer size" in text and (part := _BUFFER.search(text)):
            name = part[1]
            on_card = not (name.upper().startswith("CPU") or name.endswith("_Host") or name == "BLAS")
            sizes = self._buffers[on_card]
            sizes[part[2]] = sizes.get(part[2], 0.0) + float(part[3])

    def placement(self, *, wanted: bool, devices: Devices, moe_on_host: bool = False) -> Placement:
        card, host = self._buffers[True], self._buffers[False]
        weights, outside = card.get("model", 0.0), host.get("model", 0.0)
        on_card, layers = self._layers or (None, None)
        seen = Placement(UNKNOWN, NOT_SAID, on_card, layers, round(sum(card.values())), round(sum(host.values())))
        if devices.names == ():  # it was asked and has none, so a line that names a card is not true
            return Placement(PROCESSOR_ONLY, NO_DEVICE if wanted else NOT_WANTED, None, None, 0 if host else None,
                             seen.host_mib if host else None)
        if self._doubt or (not weights and not outside):
            return Placement(UNKNOWN, NOT_SAID)
        if not weights:
            return replace(seen, place=PROCESSOR_ONLY, reason=NOT_USED if wanted else NOT_WANTED)
        if self._layers is None and outside:
            return seen  # how many layers the part outside the card is, nobody said
        # The table of words stays in the main memory even when every layer is on the card, so a small share there is normal.
        whole = (self._layers is None or self._layers[0] == self._layers[1]) and not moe_on_host and weights >= outside
        return replace(seen, place=ON_CARD if whole else PARTLY, reason=AS_REPORTED if whole else NOT_ALL_FITS)
