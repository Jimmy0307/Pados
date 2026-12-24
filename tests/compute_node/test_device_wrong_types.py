"""An authenticated device that answers with the wrong JSON types: one closed code, and nothing left RUNNING."""
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from device_support import PROJECT_A, Device, device_chat, home_settings, serving, set_up
from test_device_product_maker import _line, _run

from pados.compute_node.chat_adapter import DeviceCallFailed, DeviceWork
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import DispatchStore
from pados.compute_node.enrolment import add_device, authorize_device, available_models
from pados.compute_node.identity import record_mac
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.product_loop.device_approval import ApprovalNow

Home = tuple[Settings, Device]
WRONG: list[dict[str, Any]] = [
    {"state": []}, {"state": None}, {"runtime": [1]}, {"artifacts": [5]}, {"artifacts": {"0": {}}}, {"artifacts": 7},
    {"artifacts": [{"path": "answer.txt"}]}, {"artifacts": [{"path": "answer.txt", "sha256": "0" * 64, "size_bytes": 1}]}, {"error_code": {"a": 1}, "state": "FAILED"}, {"error_detail": [1], "state": "FAILED"},
    {"started_at": 5}, {"finished_at": ["x"]}, {"input_items": "many"}, {"queue_delay_ms": "soon"}, {"inference_ms": {}},
    {"job_id": 5}, {"node_runtime_version": []}, {"execution": [1]}]


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Home]:
    settings, (config, code) = home_settings(tmp_path), set_up(tmp_path / "device")
    with serving(config, code) as device:
        node, evidence = add_device(settings, code)
        authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=available_models(evidence), evidence=evidence)
        yield settings, device


def _lying(device: Device, change: dict[str, Any]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def signed(facts: dict[str, Any]) -> dict[str, Any]:
        said = {**facts, **change}
        return {**said, "record_mac": record_mac(device.runtime.jobs._credential, said)}

    return signed


@pytest.mark.parametrize("change", WRONG, ids=lambda item: "-".join(item))
def test_wrong_types_end_the_work_with_a_code(home: Home, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]) -> None:
    settings, device = home
    monkeypatch.setattr(device.runtime.jobs, "_signed", _lying(device, change))
    work = DeviceWork("job", device.code.node_id, PROJECT_A, DataClassification.INTERNAL, 20)
    with pytest.raises(DeviceCallFailed) as failed:
        device_chat(settings, work).run("text")
    assert failed.value.code == "NODE_RECEIPT_INVALID"
    item = DispatchStore(load_registry(registry_path(settings)).state_dir).load(work.request_id)
    assert item is not None and not item.open and item.code == "NODE_RECEIPT_INVALID"


@pytest.mark.parametrize("change", [{"state": []}, {"runtime": [1]}, {"artifacts": [5]}], ids=str)
def test_wrong_types_end_a_product_run(home: Home, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                       change: dict[str, Any]) -> None:
    settings, device = home
    monkeypatch.setattr(device.runtime.jobs, "_signed", _lying(device, change))
    said = _line(settings)
    report = _run(settings, tmp_path, "INTERNAL", source=lambda _ref, _project: ApprovalNow(said, None))
    assert report.status.value != "COMMITTED" and "NODE_RECEIPT_INVALID" in report.model_dump_json()
    assert not any(item.open for item in DispatchStore(load_registry(registry_path(settings)).state_dir).recent())
