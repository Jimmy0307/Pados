# SPDX-License-Identifier: AGPL-3.0-only
"""What an approval says about other computers, and what follows from it when the work is sent.

The person reads the names in the summary; its last line repeats the rule and the device ids in a fixed form. That
line is what the worker reads back: a device it does not name never gets the work, whatever the rule says later. A
summary without the line (also every approval from before it existed) allows no device.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from pados.compute_node.registry import NodeRegistration

NOT_COVERED = "DEVICE_NOT_COVERED_BY_APPROVAL"
MAX_NAMED = 10


class TargetMode(StrEnum):
    LOCAL_FIRST = "LOCAL_FIRST"
    DEVICE_FIRST = "DEVICE_FIRST"
    DEVICE_ONLY = "DEVICE_ONLY"
    LOCAL_ONLY = "LOCAL_ONLY"


_WHEN = {TargetMode.LOCAL_FIRST: "If this computer has no ready model, the text may be sent to another computer",
         TargetMode.DEVICE_FIRST: "The text is sent to another computer first",
         TargetMode.DEVICE_ONLY: "The text is sent to another computer"}
_LINE = re.compile(r"other computers allowed \((LOCAL_FIRST|DEVICE_FIRST|DEVICE_ONLY)\): "
                   r"(lcn-[a-f0-9]{20}(?:, lcn-[a-f0-9]{20})*)")


@dataclass(frozen=True)
class ApprovedDevices:
    mode: TargetMode = TargetMode.LOCAL_ONLY
    node_ids: frozenset[str] = frozenset()

    def covers(self, node_id: str, *, local_ready: bool) -> bool:
        """Approved as a stand-in for this computer means: not while this computer can do the work itself."""
        return node_id in self.node_ids and not (self.mode is TargetMode.LOCAL_FIRST and local_ready)


def notice(mode: TargetMode, nodes: Sequence[NodeRegistration]) -> str:
    """The lines to put at the very end of a summary; empty when no device may get the work."""
    named = nodes[:MAX_NAMED]
    if not named or mode is TargetMode.LOCAL_ONLY:
        return ""
    names = "; ".join(" ".join((node.node_name or node.node_id).split())[:80] for node in named)
    return (f"\n{_WHEN[mode]}: {names}.\n"
            f"other computers allowed ({mode.value}): {', '.join(node.node_id for node in named)}")


def approved_devices(summary: str) -> ApprovedDevices:
    """Only the last line counts: everything above it can hold words of a title or a document."""
    found = _LINE.fullmatch(summary.rsplit("\n", 1)[-1])
    return ApprovedDevices() if found is None else ApprovedDevices(
        TargetMode(found[1]), frozenset(found[2].split(", ")))
