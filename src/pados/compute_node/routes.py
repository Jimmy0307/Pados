# SPDX-License-Identifier: AGPL-3.0-only
"""The devices page: status, a check now, taking an authorization back, and the owner's rule for where work runs.

There is no route that adds or authorizes a device. Both are done at a terminal (``pados node add`` and ``pados node
authorize``), like the authorization of a local model; the page shows the commands.
"""
# No ``from __future__ import annotations``: FastAPI must see the annotations built from the local ``control_auth``.
from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pados.compute_node.approval_notice import TargetMode
from pados.compute_node.device_registry import DeviceError, device, devices, load_registry, registry_path
from pados.compute_node.dispatch import DispatchStore
from pados.compute_node.enrolment import check_device, revoke_device
from pados.compute_node.monitor import view_state
from pados.compute_node.receipts import ReceiptLedger
from pados.compute_node.registry import NodeRegistration, NodeRegistry, load_probe
from pados.compute_node.targets import RuleStore, TargetRule
from pados.compute_node.visibility import probe_age
from pados.config import Settings

DEVICES = "/control/devices"


class RuleChange(BaseModel):
    """The rule of a project, or of one work request of it. ``mode`` null removes the rule."""

    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    request_id: UUID | None = None
    mode: TargetMode | None = None
    node_id: str | None = Field(default=None, pattern=r"^lcn-[a-f0-9]{20}$")


def _device_view(registry: NodeRegistry, node: NodeRegistration) -> dict[str, Any]:
    probe = load_probe(registry.state_dir, node.node_id) or {}
    descriptor = probe.get("descriptor") or {}
    last = ReceiptLedger(registry.state_dir).latest(node.node_id)
    stale = probe_age(probe.get("probed_at")) > registry.probe_max_age_seconds
    return {
        "node_id": node.node_id, "name": node.node_name or descriptor.get("node_name"), "address": node.endpoint,
        "encrypted": node.endpoint.startswith("https://"), "authorized": node.authorized,
        "projects": list(node.project_ids), "allowed_models": list(node.allowed_models),
        "highest_classification": node.max_classification.value,
        "state": "STALE" if stale else probe.get("state", "UNKNOWN"), "reasons": list(probe.get("reasons", []))[:5],
        "last_checked": probe.get("probed_at"), "last_seen": probe.get("last_successful_check"),
        "platform": descriptor.get("platform"), "capabilities": descriptor.get("capabilities", []),
        "models": [{"model_id": item["model_id"], "availability": item["availability"]}
                   for item in descriptor.get("models", [])],
        "load": descriptor.get("current_load"), "measured_resources": descriptor.get("measured_resources"),
        "last_receipt": None if last is None else {"receipt_hash": last["receipt_hash"], "status": last["status"],
                                                   "model_id": last["model_id"], "finished_at": last["finished_at"]}}


def _rule_view(rule: TargetRule) -> dict[str, Any]:
    return {"mode": rule.mode.value, "node_id": rule.node_id}


def devices_page(settings: Settings, project_id: str | None, request_id: str | None = None) -> dict[str, Any]:
    registry = load_registry(registry_path(settings))
    rules = RuleStore(registry.state_dir)
    return {"status": "ok", "devices": [_device_view(registry, node) for node in devices(registry)],
            "work": [view_state(item) for item in DispatchStore(registry.state_dir).recent()
                     if project_id is None or item.project_id == project_id],
            "rule": _rule_view(rules.rule(project_id, request_id)) if project_id else None,
            "wait_seconds": registry.reattach_seconds}


def _answer(handler: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return handler()
    except DeviceError as exc:
        raise HTTPException(status_code=404 if exc.code == "DEVICE_NOT_REGISTERED" else 409, detail=exc.code) from exc
    except (OSError, ValueError, ValidationError) as exc:
        raise HTTPException(status_code=409, detail="DEVICE_LIST_UNREADABLE") from exc


def _set_rule(settings: Settings, change: RuleChange) -> dict[str, Any]:
    registry = load_registry(registry_path(settings))
    project, request = str(change.project_id), None if change.request_id is None else str(change.request_id)
    rule = None
    if change.mode is not None:
        try:
            rule = TargetRule(change.mode, change.node_id)
        except ValueError:
            raise DeviceError("DEVICE_RULE_INVALID") from None
    if rule is not None and rule.node_id is not None and not device(registry, rule.node_id).admits_project(project):
        raise DeviceError("DEVICE_NOT_AUTHORIZED_FOR_PROJECT")
    store = RuleStore(registry.state_dir)
    store.set("projects" if request is None else "requests", request or project, rule)
    return {"status": "ok", "rule": _rule_view(store.rule(project, request))}


def register_device_routes(app: FastAPI, settings: Settings, *, control_auth: Any) -> None:
    ControlAuth = Annotated[None, control_auth]

    @app.get(DEVICES)
    def device_list(_: ControlAuth, project_id: UUID | None = None, request_id: UUID | None = None) -> object:
        return _answer(lambda: devices_page(settings, str(project_id) if project_id else None,
                                            str(request_id) if request_id else None))

    @app.post(DEVICES + "/{node_id}/check")
    def device_check(node_id: str, _: ControlAuth) -> object:
        def _check() -> dict[str, Any]:
            node, _evidence = check_device(settings, node_id)
            return {"status": "ok", "device": _device_view(load_registry(registry_path(settings)), node)}

        return _answer(_check)

    @app.post(DEVICES + "/{node_id}/revoke")
    def device_revoke(node_id: str, _: ControlAuth) -> object:
        return _answer(lambda: {"status": "ok", "node_id": revoke_device(settings, node_id).node_id})

    @app.post(DEVICES + "/rule")
    def device_rule(payload: RuleChange, _: ControlAuth) -> object:
        return _answer(lambda: _set_rule(settings, payload))
