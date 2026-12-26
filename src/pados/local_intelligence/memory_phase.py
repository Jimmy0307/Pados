# SPDX-License-Identifier: AGPL-3.0-only
"""How much memory belongs to one model, and to nothing else.

``nvidia-smi`` shows the use of the whole card; on Windows it does not say how much each program has. So a figure of the
card alone is never the figure of a model. What is written down here, and what kind of number it is:

* MEASURED by the runtime: the size it reports for the model, and how much of that is on the card. It leaves out what the
  driver and a file for pictures need, so it is a lower end.
* DERIVED: the card while the model is loaded, less the same card without it, before and after. Other programs are in both
  figures and cancel out while they stand still. ``spread_mib`` is how far the figure without the model moved. That is the
  uncertainty, and the upper end is the one that is used.
* UNKNOWN: neither can be had. Then there is no figure and no profile.

A model that the runtime keeps in the main memory has no share of the card at all, whatever the card shows.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any, Protocol

CARD, PROCESSOR = "CARD", "PROCESSOR"
# Where the figure of the card comes from.
DIFFERENCE, OF_THE_PROCESS, SESSION, NONE = "CARD_DIFFERENCE", "PROCESS", "EXCLUSIVE_SESSION", "NONE"
STEADY_MIB = 64  # the card moves by a few MiB by itself
CYCLES = 3
USED = "MODEL_USED_DURING_MEASUREMENT"
SETTLE_SECONDS, SETTLE_STEP = 12.0, 0.5
_MIB = 2**20


@dataclass(frozen=True)
class ModelMemory:
    """The own memory of one model at ``context_tokens``. ``refusal`` is set when it can not be known."""

    context_tokens: int
    place: str | None = None
    basis: str = NONE
    card_mib: int = 0  # the upper end; 0 on the processor
    spread_mib: int = 0
    reported_mib: int = 0  # all of the model, as the runtime itself says
    reported_card_mib: int = 0
    refusal: str | None = None
    partly: bool = False  # a part of the layers runs on the processor

    def record(self) -> dict[str, Any]:
        return {"record_type": "memory", **asdict(self)}


def read_record(item: dict[str, Any]) -> ModelMemory:
    return ModelMemory(**{key: value for key, value in item.items() if key not in {"record_type", "at"}})


def derived(context: int, *, before: int | None, loaded: int | None, after: int | None, reported: int,
            reported_card: int) -> ModelMemory:
    """One cycle: the card without the model, with it, and without it again."""
    if reported and reported_card == 0:
        return ModelMemory(context, PROCESSOR, reported_mib=reported)
    if before is None or loaded is None or after is None or not reported:
        return ModelMemory(context, refusal="GPU_MEMORY_NOT_MEASURED")
    spread, card = abs(before - after), max(loaded - min(before, after), reported_card)
    found = ModelMemory(context, CARD, DIFFERENCE, card, spread, reported, reported_card)
    # Less than the runtime put there means that others gave memory back in between: the difference is not of this model.
    short = reported_card - (loaded - min(before, after))
    if spread > max(512, reported_card // 4) or short > STEADY_MIB:
        return ModelMemory(context, CARD, spread_mib=max(spread, short), reported_mib=reported,
                           reported_card_mib=reported_card, refusal="GPU_MEMORY_BASE_MOVED")
    return found


class ModelUsed(Exception):
    """The model did not leave the memory, or came back by itself: somebody else uses it, and no figure would be its own."""


class Runtime(Protocol):
    def get(self, path: str) -> dict[str, Any]: ...
    def unload(self, model: str) -> None: ...


def _loaded(client: Runtime, model: str) -> dict[str, Any] | None:
    found = client.get("/api/ps").get("models") or []
    return next((item for item in found if item.get("name") == model), None)


def _mib(value: object) -> int:
    return -(-value // _MIB) if isinstance(value, int) else 0


@dataclass
class MemoryPhase:
    """Load and unload the model until one cycle passes in which nothing else on the card moved."""

    client: Runtime
    model: str
    load: Callable[[int], object]  # one short answer in a window of this size
    card: Callable[[], int | None]  # MiB in use on the whole card
    sleep: Callable[[float], None] = time.sleep

    def _without(self) -> int | None:
        """The card without the model: the program that had it needs a moment to go."""
        self.client.unload(self.model)
        last, waited, left = None, 0.0, False
        while waited < SETTLE_SECONDS:
            gone = _loaded(self.client, self.model) is None
            if left and not gone:
                raise ModelUsed
            left = gone
            now = self.card() if gone else None
            if gone and now is None:
                return None  # no reading of the card can be had
            if now is not None and last is not None and abs(now - last) <= STEADY_MIB:
                return now
            last, waited = now, waited + SETTLE_STEP
            self.sleep(SETTLE_STEP)
        if not left:
            raise ModelUsed
        return last

    def release(self) -> None:
        """Unload, and be sure that nobody else holds the model."""
        self._without()

    def _cycle(self, context: int, before: int | None) -> tuple[ModelMemory, int | None]:
        self.load(context)
        seen = _loaded(self.client, self.model) or {}
        while_loaded = self.card()
        after = self._without()
        return derived(context, before=before, loaded=while_loaded, after=after, reported=_mib(seen.get("size")),
                       reported_card=_mib(seen.get("size_vram"))), after

    def run(self, context: int) -> ModelMemory:
        before, best = self._without(), None
        for _ in range(CYCLES):
            found, before = self._cycle(context, before)
            if best is None or (found.refusal is not None, found.spread_mib) < (best.refusal is not None, best.spread_mib):
                best = found
            if best.refusal is None and best.spread_mib <= STEADY_MIB:
                break
            if best.refusal == "GPU_MEMORY_NOT_MEASURED":
                break  # there is no reading of the card at all
        assert best is not None
        return best


def base_context(raw_ps: list[dict[str, Any]], default: int = 8192) -> int:
    """The largest window in which the runtime kept the whole model on the card, or the usual one."""
    whole = [int(item.get("context_length") or 0) for entry in raw_ps for item in entry.get("models") or []
             if isinstance(item.get("size"), int) and item.get("size") == item.get("size_vram")]
    return max(whole, default=0) or default


def of_a_process(context: int, port: int, apps: Callable[[], dict[int, int | None] | None]) -> ModelMemory:
    """The figure of the driver for the program that answers at this port. Windows gives none; that is said, not guessed."""
    import psutil  # type: ignore[import-untyped]

    unknown, listed = ModelMemory(context, refusal="GPU_MEMORY_NOT_ATTRIBUTABLE"), apps()
    if not listed:
        return unknown
    try:
        owner = next((item.pid for item in psutil.net_connections("tcp")
                      if item.status == psutil.CONN_LISTEN and item.laddr.port == port and item.pid), None)
        family = {owner, *(item.pid for item in psutil.Process(owner).children(recursive=True))} if owner else set()
    except psutil.Error:
        return unknown
    own = [listed[pid] for pid in family if pid in listed]
    used = sum(item for item in own if item is not None)
    if not own or None in own or not used:
        return unknown
    return ModelMemory(context, CARD, OF_THE_PROCESS, used, 0, used, used)

