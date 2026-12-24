# SPDX-License-Identifier: AGPL-3.0-only
"""What an approval says about other computers, and what follows from it when the work is sent.

The person reads the names in the summary; its last line repeats the rule and names each device by its id and the
SHA-256 of its certificate. That line is what the worker reads back: a device it does not name never gets the work,
whatever the rule says later, and another computer that uses the same id has another certificate. A summary without the
line (also every approval from before it had this form) allows no device.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from pados.compute_node.registry import NodeRegistration
from pados.compute_node.transport import certificate_fingerprint
from pados.execution.context import REDACTED_MARKER, redact

NOT_COVERED = "DEVICE_NOT_COVERED_BY_APPROVAL"
NO_PICTURES = "DEVICE_TAKES_NO_PICTURES"  # a device gets text only: its model would describe what it never saw
MAX_NAMED = 10


class TargetMode(StrEnum):
    LOCAL_FIRST = "LOCAL_FIRST"
    DEVICE_FIRST = "DEVICE_FIRST"
    DEVICE_ONLY = "DEVICE_ONLY"
    LOCAL_ONLY = "LOCAL_ONLY"


_WHEN = {TargetMode.LOCAL_FIRST: "If this computer has no ready model, the text may be sent to another computer",
         TargetMode.DEVICE_FIRST: "The text is sent to another computer first",
         TargetMode.DEVICE_ONLY: "The text is sent to another computer"}
_ONE = r"lcn-[a-f0-9]{20} certificate sha256 [a-f0-9]{64}"
_LINE = re.compile(rf"other computers allowed \((LOCAL_FIRST|DEVICE_FIRST|DEVICE_ONLY)\): ({_ONE}(?:, {_ONE})*)")


def named(node: NodeRegistration) -> str | None:
    """The device as the approval names it. One without a certificate cannot be told from another, so it has no name."""
    if node.tls_certificate is None:
        return None
    return f"{node.node_id} certificate sha256 {certificate_fingerprint(node.tls_certificate)}"


@dataclass(frozen=True)
class ApprovedDevices:
    mode: TargetMode = TargetMode.LOCAL_ONLY
    names: frozenset[str] = frozenset()

    def covers(self, node: NodeRegistration, *, local_ready: bool) -> bool:
        """Approved as a stand-in for this computer means: not while this computer can do the work itself."""
        return named(node) in self.names and not (self.mode is TargetMode.LOCAL_FIRST and local_ready)


def notice(mode: TargetMode, nodes: Sequence[NodeRegistration]) -> str:
    """The lines to put at the very end of a summary; empty when no device may get the work."""
    found = [(node.node_name or node.node_id, name) for node in nodes if (name := named(node)) is not None][:MAX_NAMED]
    if not found or mode is TargetMode.LOCAL_ONLY:
        return ""
    shown = "; ".join(" ".join(title.split())[:80] for title, _ in found)
    return f"\n{_WHEN[mode]}: {shown}.\nother computers allowed ({mode.value}): {', '.join(name for _, name in found)}"


def approved_devices(summary: str) -> ApprovedDevices:
    """Only the last line counts: everything above it can hold words of a title or a document."""
    found = _LINE.fullmatch(summary.rsplit("\n", 1)[-1])
    return ApprovedDevices() if found is None else ApprovedDevices(
        TargetMode(found[1]), frozenset(found[2].split(", ")))


def shown_summary(summary: str) -> str:
    """The summary for the page. Text that looks like a key is hidden, but which devices get the work stays visible."""
    if redact(summary) == summary or not approved_devices(summary).names:
        return redact(summary)
    head, _, line = summary.rpartition("\n")
    text, _, where = head.rpartition("\n")
    shown = redact(text), redact(where)
    if shown == (text, where):  # only the parts together look like a key
        shown = REDACTED_MARKER, REDACTED_MARKER
    return "\n".join((*shown, line))
