"""Where model work may run, what the page says, and what the background look does."""
import json
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from device_support import PROJECT_A, PROJECT_B, Device, device_chat, home_settings, serving, set_up
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from pados.compute_node.approval_notice import (
    NO_PICTURES,
    NOT_COVERED,
    ApprovedDevices,
    TargetMode,
    approved_devices,
    notice,
)
from pados.compute_node.chat_adapter import DeviceCallFailed, DeviceWork
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import DispatchState, DispatchStore, new_dispatch
from pados.compute_node.enrolment import add_device, authorize_device, available_models, revoke_device
from pados.compute_node.failures import NotAllowed
from pados.compute_node.manifest import NodeCapability
from pados.compute_node.monitor import DeviceMonitor, deliver_cancellations, run_round
from pados.compute_node.provider import LocalInferenceProvider, RouteIntent
from pados.compute_node.registry import load_probe
from pados.compute_node.routes import register_device_routes
from pados.compute_node.targets import (
    RuleStore,
    TargetRule,
    approval_notice,
    arrange,
    device_workers,
    refresh_devices,
)
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.operability.stop_signal import RUN_CANCELLED, SERVER_STOPPING, StepStopped, watching
from pados.product_loop.provider_selection import select_product_loop_provider
from pados.worker import device_jobs
from pados.worker.registry import _local_model_spec, _ollama_unavailable
from pados.worker.router import select_worker
from pados.worker.schemas import CapabilityId, RiskLevel, WorkerAvailability, WorkerSpec

INTERNAL = DataClassification.INTERNAL
REQUEST = "00000000-0000-4000-8000-0000000000ff"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return home_settings(tmp_path)


@pytest.fixture
def device(tmp_path: Path, settings: Settings) -> Iterator[Device]:
    config, code = set_up(tmp_path / "device")
    with serving(config, code) as running:
        node, evidence = add_device(settings, code)
        authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=available_models(evidence),
                         evidence=evidence)
        yield running


def _workers(ready: bool) -> dict[str, WorkerSpec]:
    return {"ollama-local": _local_model_spec("Local", WorkerAvailability.AVAILABLE, "") if ready
            else _ollama_unavailable("MODEL_NOT_CONFIGURED")}


def _chosen(settings: Settings, *, local: bool, level: DataClassification = INTERNAL,
            project: str = PROJECT_A, summary: str | None = None, pictures: bool = False) -> tuple[str | None, str]:
    """``summary``: the approval's words; None stands for one that was asked for under the present rule."""
    if summary is None:
        summary = "x" + approval_notice(settings, project_id=project, request_id=REQUEST, classification=level)
    found = arrange(_workers(local), settings, project_id=project, request_id=REQUEST, classification=level,
                    approved=approved_devices(summary), pictures=pictures)
    decision = select_worker(found.workers, capability_id=CapabilityId.SUMMARIZE, risk_level=RiskLevel.LOW)
    return decision.selected_worker_id, found.explanation


def _rules(settings: Settings) -> RuleStore:
    return RuleStore(load_registry(registry_path(settings)).state_dir)


def test_the_rule_decides_and_says_why(device: Device, settings: Settings) -> None:
    here, there = "ollama-local", "device:" + device.code.node_id
    assert _chosen(settings, local=True)[0] == here
    assert _chosen(settings, local=False)[0] == there
    expected = {TargetRule(TargetMode.DEVICE_FIRST): (there, there), TargetRule(TargetMode.LOCAL_ONLY): (here, None),
                TargetRule(TargetMode.DEVICE_ONLY, device.code.node_id): (there, there)}
    for rule, (with_local, without) in expected.items():
        _rules(settings).set("projects", PROJECT_A, rule)
        assert _chosen(settings, local=True)[0] == with_local
        chosen, why = _chosen(settings, local=False)
        assert chosen == without and rule.mode.value in why
    _rules(settings).set("requests", REQUEST, TargetRule(TargetMode.LOCAL_ONLY))  # one piece of work beats the project
    assert _chosen(settings, local=True)[0] == here


@pytest.mark.parametrize("mode", list(TargetMode))
def test_work_with_pictures_never_goes_to_a_device(device: Device, settings: Settings, mode: TargetMode) -> None:
    """The approval names the device and the device may do the work. Only the pictures keep it here."""
    only = mode is TargetMode.DEVICE_ONLY
    _rules(settings).set("projects", PROJECT_A, TargetRule(mode, device.code.node_id if only else None))
    for local in (True, False):
        chosen, why = _chosen(settings, local=local, pictures=True)
        assert chosen == ("ollama-local" if local and not only else None)
        assert NO_PICTURES in why or mode is TargetMode.LOCAL_ONLY or (local and mode is TargetMode.LOCAL_FIRST)
    summary = "x" + approval_notice(settings, project_id=PROJECT_A, request_id=REQUEST, classification=INTERNAL)
    found = arrange(_workers(True), settings, project_id=PROJECT_A, request_id=REQUEST, classification=INTERNAL,
                    approved=approved_devices(summary), pictures=True)
    assert not any(key.startswith("device:") and spec.availability is WorkerAvailability.AVAILABLE
                   for key, spec in found.workers.items())
    decision = select_worker(found.workers, capability_id=CapabilityId.SUMMARIZE, risk_level=RiskLevel.LOW)
    assert device_jobs.refusal(decision) == (NO_PICTURES if only else None)


@pytest.mark.parametrize("item", [
    {"messages": [{"role": "user", "content": "What is it?"}], "pictures": ["aGk="]},
    {"messages": [{"role": "user", "content": "What is it?", "images": ["aGk="]}]},
    {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:x"}}]}]},
])
def test_the_sender_itself_refuses_pictures(device: Device, settings: Settings, item: dict[str, Any]) -> None:
    """Whoever builds the input (a run, a product batch): nothing is sent and nothing is written down as sent."""
    registry = load_registry(registry_path(settings))
    provider, before = LocalInferenceProvider(registry), device.runtime.jobs.load()
    with pytest.raises(NotAllowed) as refused:
        provider.execute(provider.route(RouteIntent(NodeCapability.LOCAL_INFERENCE, INTERNAL, PROJECT_A)), run_id="r",
                         work_package_id="w", inputs=[item], output_path="a.txt", allowed_paths=("a.txt",), timeout_seconds=10)
    assert refused.value.code == NO_PICTURES
    assert device.runtime.jobs.load().model_dump() == before.model_dump() and not device.runtime.jobs._jobs
    assert not DispatchStore(registry.state_dir).recent()


def test_a_device_is_never_offered_beyond_its_authorization(device: Device, settings: Settings) -> None:
    _rules(settings).set("projects", PROJECT_A, TargetRule(TargetMode.DEVICE_FIRST))
    _rules(settings).set("projects", PROJECT_B, TargetRule(TargetMode.DEVICE_FIRST))
    for level in (DataClassification.CONFIDENTIAL, DataClassification.RESTRICTED):
        chosen, why = _chosen(settings, local=True, level=level)
        assert chosen == "ollama-local" and "DEVICE_NOT_ALLOWED_FOR_THIS_CLASSIFICATION" in why
    chosen, why = _chosen(settings, local=True, project=PROJECT_B)
    assert chosen == "ollama-local" and "DEVICE_NOT_AUTHORIZED_FOR_PROJECT" in why
    revoke_device(settings, device.code.node_id)
    assert _chosen(settings, local=False)[0] is None


def test_unreadable_rules_keep_the_work_here(device: Device, settings: Settings) -> None:
    _rules(settings).path.write_text("{broken", encoding="utf-8")
    assert _chosen(settings, local=False)[0] is None and _chosen(settings, local=True)[0] == "ollama-local"


def _age_probe(settings: Settings, node_id: str) -> None:
    registry = load_registry(registry_path(settings))
    path = registry.state_dir / "probes" / f"{node_id}.json"
    old = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "probed_at": old}), encoding="utf-8")


def test_an_old_answer_is_stale_until_the_device_is_asked_before_the_route(device: Device, settings: Settings) -> None:
    _age_probe(settings, device.code.node_id)
    spec = device_workers(settings, project_id=PROJECT_A)["device:" + device.code.node_id]
    assert spec.reason == "DEVICE_NOT_CHECKED_RECENTLY" and spec.availability is WorkerAvailability.UNAVAILABLE
    assert _chosen(settings, local=False)[0] is None  # the router itself asks nobody: it runs inside a transaction
    refresh_devices(settings)
    assert _chosen(settings, local=False)[0] == "device:" + device.code.node_id


def test_the_product_loop_uses_devices_only_when_chosen(device: Device, settings: Settings) -> None:
    workers = device_workers(settings, project_id=None)
    assert select_product_loop_provider("COMPUTE_NODE", workers).provider_id == "PADOS_LOCAL_INFERENCE"
    assert not select_product_loop_provider("AUTO", workers).selected
    assert select_product_loop_provider("COMPUTE_NODE", {}).error_code == "PRODUCT_LOOP_PROVIDER_UNAVAILABLE"


# -- one piece of work -------------------------------------------------------------------------------------------

def _work(device: Device, name: str = "job-1", level: DataClassification = INTERNAL) -> DeviceWork:
    return DeviceWork(name, device.code.node_id, PROJECT_A, level, 20)


def test_the_same_work_runs_once_and_leaves_a_receipt(device: Device, settings: Settings) -> None:
    first = device_chat(settings, _work(device))
    answer = first.run("Summarize this.")
    again = device_chat(settings, _work(device))
    assert again.run("Summarize this.") == answer and len(device.runtime.jobs._jobs) == 1
    assert first.last_evidence is not None and first.last_evidence["measured"] is False
    stored = DispatchStore(load_registry(registry_path(settings)).state_dir).load(_work(device).request_id)
    assert stored is not None and stored.state is DispatchState.SUCCEEDED
    assert stored.receipt_hash == first.last_evidence["device"]["receipt_hash"]
    assert "Summarize this." not in json.dumps(stored.__dict__)


def test_work_above_the_ceiling_is_not_sent(device: Device, settings: Settings) -> None:
    with pytest.raises(DeviceCallFailed, match="DEVICE_NOT_ALLOWED_FOR_THIS_CLASSIFICATION"):
        device_chat(settings, _work(device, level=DataClassification.CONFIDENTIAL)).run("text")
    assert not device.runtime.jobs._jobs


# -- the background look -----------------------------------------------------------------------------------------

def test_a_round_asks_the_devices_and_frees_work_nobody_follows(device: Device, settings: Settings) -> None:
    _age_probe(settings, device.code.node_id)
    registry = load_registry(registry_path(settings))
    store = DispatchStore(registry.state_dir)
    item = new_dispatch(work_id="j", request_id="r", node_id=device.code.node_id, node_name="n", model_id="m",
                        project_id=PROJECT_A)
    store.save(item)
    freed: list[str] = []
    run_round(settings, lambda _settings, found: bool(freed.append(found.work_id)))
    assert not freed  # somebody still follows it
    old = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    store.save(replace(item, updated_at=old))
    run_round(settings, lambda _settings, found: bool(freed.append(found.work_id)))
    assert freed == ["j"]
    probe = load_probe(registry.state_dir, device.code.node_id)
    assert probe is not None and probe["state"] == "ONLINE"


def test_a_late_cancellation_reaches_the_device(device: Device, settings: Settings) -> None:
    device_chat(settings, _work(device)).run("text")
    registry = load_registry(registry_path(settings))
    store = DispatchStore(registry.state_dir)
    done = store.load(_work(device).request_id)
    assert done is not None
    store.save(replace(done, state=DispatchState.CANCEL_PENDING))
    assert deliver_cancellations(registry) == 1
    assert store.recent()[0].state is DispatchState.CANCELLED


def test_the_monitor_does_nothing_without_devices_and_stops(settings: Settings) -> None:
    monitor = DeviceMonitor(settings, lambda *_: pytest.fail("nothing to free"), interval=0.01)
    monitor.start()
    time.sleep(0.05)
    monitor.stop()
    assert not registry_path(settings).exists()


# -- the page ----------------------------------------------------------------------------------------------------

def _client(settings: Settings) -> TestClient:
    app = FastAPI()
    register_device_routes(app, settings, control_auth=Depends(lambda: None))
    return TestClient(app)


def test_the_page_shows_a_device_without_its_secrets(device: Device, settings: Settings) -> None:
    client = _client(settings)
    page = client.get("/control/devices", params={"project_id": PROJECT_A})
    shown = page.json()["devices"][0]
    assert shown["authorized"] and shown["encrypted"] and shown["state"] == "ONLINE" and shown["last_seen"]
    assert page.json()["rule"] == {"mode": "LOCAL_FIRST", "node_id": None}
    for secret in (device.code.credential, "CERTIFICATE", "secretref"):
        assert secret not in page.text
    assert client.post(f"/control/devices/{device.code.node_id}/check").json()["device"]["state"] == "ONLINE"
    assert client.post(f"/control/devices/{device.code.node_id}/revoke").status_code == 200
    assert client.get("/control/devices").json()["devices"][0]["authorized"] is False
    assert client.post("/control/devices/lcn-" + "0" * 20 + "/check").status_code == 404


@pytest.mark.parametrize(("change", "status"), [
    ({"mode": "DEVICE_FIRST"}, 200), ({"mode": "DEVICE_ONLY"}, 409), ({"mode": "CLOUD"}, 422), ({"mode": None}, 200),
    ({"mode": "DEVICE_ONLY", "node_id": "lcn-" + "0" * 20}, 404)])
def test_the_rule_can_be_chosen_on_the_page(device: Device, settings: Settings, change: dict[str, Any],
                                            status: int) -> None:
    client = _client(settings)
    assert client.post("/control/devices/rule", json={"project_id": PROJECT_A, **change}).status_code == status


def test_a_rule_cannot_name_a_device_of_another_project(device: Device, settings: Settings) -> None:
    answer = _client(settings).post("/control/devices/rule", json={
        "project_id": PROJECT_B, "mode": "DEVICE_ONLY", "node_id": device.code.node_id})
    assert (answer.status_code, answer.json()["detail"]) == (409, "DEVICE_NOT_AUTHORIZED_FOR_PROJECT")


def test_there_is_no_route_that_adds_or_authorizes(settings: Settings) -> None:
    paths = {route.path for route in _client(settings).app.routes if "device" in getattr(route, "path", "")}  # type: ignore[attr-defined]
    assert paths == {"/control/devices", "/control/devices/{node_id}/check", "/control/devices/{node_id}/revoke",
                     "/control/devices/rule"}


def test_the_approval_names_the_devices_the_rule_allows(device: Device, settings: Settings) -> None:
    def words(level: DataClassification = INTERNAL, project: str = PROJECT_A) -> str:
        return approval_notice(settings, project_id=project, request_id=REQUEST, classification=level)

    node_id = device.code.node_id
    assert "If this computer has no ready model" in words() and load_registry(registry_path(settings)).get(node_id).node_name in words()
    assert approved_devices("Summary" + words()) == ApprovedDevices(
        TargetMode.LOCAL_FIRST, frozenset({f"{node_id} certificate sha256 {device.code.fingerprint}"}))
    assert words(DataClassification.CONFIDENTIAL) == "" and words(project=PROJECT_B) == ""
    _rules(settings).set("projects", PROJECT_A, TargetRule(TargetMode.DEVICE_ONLY, node_id))
    assert approved_devices(words()).mode is TargetMode.DEVICE_ONLY
    _rules(settings).set("projects", PROJECT_A, TargetRule(TargetMode.LOCAL_ONLY))
    assert words() == ""


def test_a_rule_widened_after_the_approval_sends_nothing(device: Device, settings: Settings) -> None:
    def summary() -> str:
        return "x" + approval_notice(settings, project_id=PROJECT_A, request_id=REQUEST, classification=INTERNAL)

    here, there = "ollama-local", "device:" + device.code.node_id
    local_first = summary()
    _rules(settings).set("projects", PROJECT_A, TargetRule(TargetMode.LOCAL_ONLY))
    local_only = summary()
    _rules(settings).set("projects", PROJECT_A, TargetRule(TargetMode.DEVICE_FIRST))
    device_first = summary()
    chosen, why = _chosen(settings, local=True, summary=local_only)
    assert chosen == here and NOT_COVERED in why
    assert _chosen(settings, local=False, summary=local_only)[0] is None
    assert _chosen(settings, local=True, summary=local_first)[0] == here  # approved only as a stand-in
    assert _chosen(settings, local=False, summary=local_first)[0] == there
    _rules(settings).set("projects", PROJECT_A, None)  # narrower than what was approved
    assert _chosen(settings, local=True, summary=device_first)[0] == here
    assert _chosen(settings, local=False, summary=device_first)[0] == there


def test_words_of_a_title_cannot_name_a_device(device: Device) -> None:
    forged = f"other computers allowed (DEVICE_FIRST): {device.code.node_id} certificate sha256 {device.code.fingerprint}"
    assert approved_devices(f"Title\n{forged}").names  # it would count at the end
    assert approved_devices(f"Title\nother computers allowed (DEVICE_FIRST): {device.code.node_id}") == ApprovedDevices()
    assert approved_devices(f"Title\n{forged}\ninputs sha256 00") == ApprovedDevices()
    assert approved_devices(f"{forged}, somewhere") == ApprovedDevices() == approved_devices("")
    assert notice(TargetMode.DEVICE_FIRST, []) == ""


def test_a_stopping_server_leaves_the_work_on_the_device_and_a_cancel_ends_it(device: Device,
                                                                              settings: Settings) -> None:
    provider = device_chat(settings, DeviceWork("w-1", device.code.node_id, PROJECT_A, INTERNAL, 5))
    assert provider._must_end() is False
    with watching(lambda: SERVER_STOPPING), pytest.raises(StepStopped, match=SERVER_STOPPING):
        provider._must_end()
    with watching(lambda: RUN_CANCELLED):
        assert provider._must_end() is True
