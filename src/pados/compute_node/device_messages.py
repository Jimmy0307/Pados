# SPDX-License-Identifier: AGPL-3.0-only
"""What this computer still has to tell a device about work that is over here: end it, or delete the answer.

These messages only take away, so they need no permission: a device whose authorization was revoked still hears that its
work was cancelled. They carry ids and nothing of the work.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from enum import StrEnum

from pados.compute_node.device_registry import DeviceError, device
from pados.compute_node.dispatch import Dispatch, DispatchState, DispatchStore
from pados.compute_node.registry import NodeClient, NodeClientError, NodeProber, NodeRegistry

NOT_CONFIRMED = "DEVICE_REMOVED_BEFORE_IT_CONFIRMED"


class Told(StrEnum):
    YES = "YES"
    NOT_NOW = "NOT_NOW"
    NEVER = "NEVER"  # the device or its credential is no longer here


def _tell(registry: NodeRegistry, item: Dispatch, message: Callable[[NodeClient], object]) -> Told:
    try:
        node = device(registry, item.node_id)
    except DeviceError:
        return Told.NEVER
    prober = NodeProber(registry)
    try:
        with prober.boundary.resolved({node.auth_ref}, authorized_refs={node.auth_ref}) as values:
            client = prober.client(node, values[node.auth_ref].reveal())
            try:
                message(client)
            finally:
                client.close()
    except NodeClientError as exc:
        return Told.YES if exc.code == "JOB_NOT_FOUND" else Told.NOT_NOW
    except PermissionError:
        return Told.NEVER
    return Told.YES


def _now() -> str:
    return datetime.now(UTC).isoformat()


def settle_cancellation(registry: NodeRegistry, item: Dispatch) -> Told:
    """CANCELLED once the device confirmed it; a device that was removed can not confirm any more, and the file says so."""
    told = _tell(registry, item, lambda client: client.cancel_request(item.request_id) if item.device_job_id is None
                 else client.cancel(item.device_job_id))
    if told is not Told.NOT_NOW:
        DispatchStore(registry.state_dir).save(replace(
            item, state=DispatchState.CANCELLED, updated_at=_now(), answer_on_device=False,
            code=item.code if told is Told.YES else NOT_CONFIRMED))
    return told


def settle_answer(registry: NodeRegistry, item: Dispatch) -> Told:
    told = _tell(registry, item, lambda client: client.delete_answer(str(item.device_job_id)))
    if told is not Told.NOT_NOW:
        DispatchStore(registry.state_dir).save(replace(item, answer_on_device=False))
    return told
