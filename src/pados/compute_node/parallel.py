# SPDX-License-Identifier: AGPL-3.0-only
"""One task per device at the same time, so that a slow or broken device delays nobody else."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor

from pados.compute_node.registry import NodeRegistration
from pados.logging_config import get_logger

MAX_AT_ONCE = 16
_LOG = get_logger("pados.compute_node.parallel")


def each_apart(nodes: Sequence[NodeRegistration], task: Callable[[NodeRegistration], object]) -> None:
    """Returns when all tasks ended. A failing task is written to the log and ends no other one."""
    if not nodes:
        return

    def run(node: NodeRegistration) -> None:
        try:
            task(node)
        except Exception as exc:  # noqa: BLE001 - one device must not end the round for the others
            _LOG.warning("device.task_failed", node_id=node.node_id, error=type(exc).__name__)

    with ThreadPoolExecutor(max_workers=min(MAX_AT_ONCE, len(nodes)), thread_name_prefix="pados-device") as pool:
        list(pool.map(run, nodes))
