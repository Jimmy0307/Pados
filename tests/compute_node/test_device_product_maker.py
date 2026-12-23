"""``PADOS_PRODUCT_LOOP_PROVIDER=COMPUTE_NODE``: a governed run on a device that was added and authorized (TLS)."""
import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from device_support import PROJECT_A, PROJECT_B, Device, home_settings, serving, set_up

from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import DispatchState, DispatchStore
from pados.compute_node.enrolment import add_device, authorize_device, available_models, revoke_device
from pados.compute_node.product_maker import DeviceProductMaker
from pados.config import Settings
from pados.product_loop.schemas import GoalRequest, ProductLoopReport
from pados.product_loop.service import ProductLoopService
from pados.product_loop.state import InMemoryP6_19BStateGateway
from pados.product_loop.validation import FileValidator
from tests.product_loop_approval import approved

TARGET = "docs/BRIEF.md"


@pytest.fixture
def home(tmp_path: Path) -> Iterator[tuple[Settings, Device]]:
    settings, (config, code) = home_settings(tmp_path), set_up(tmp_path / "device")
    with serving(config, code) as device:
        node, evidence = add_device(settings, code)
        authorize_device(settings, node.node_id, projects=(PROJECT_A,), models=available_models(evidence), evidence=evidence)
        yield settings, device


def _run(settings: Settings, tmp_path: Path, level: object, project: str = PROJECT_A) -> ProductLoopReport:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = InMemoryP6_19BStateGateway(tmp_path / "objects")
    maker: Any = DeviceProductMaker(workspace, settings=settings, classification_source=lambda _scope: level)
    loop = ProductLoopService(maker=maker, validator=FileValidator(), state_gateway=gateway,
                              approved_workspace_root=workspace)
    request = GoalRequest.model_validate({
        "goal": "brief", "workspace_root": str(workspace), "scope_id": project, "idempotency_key": "k", "authorized": True,
        "changes": [{"path": TARGET, "content": "Write one line."}],
        "acceptance_criteria": [{"criterion_id": "c", "check": "FILE_CONTAINS", "target_path": TARGET,
                                 "expected_text": "Deterministic local completion"},
                                {"criterion_id": "s", "check": "CHANGED_PATHS_SCOPED"}]})
    return asyncio.run(loop.execute(approved(request, gateway)))


def test_a_run_is_made_on_the_device_and_shown_with_its_receipt(home: tuple[Settings, Device], tmp_path: Path) -> None:
    settings, device = home
    report = _run(settings, tmp_path, "INTERNAL")
    assert report.status.value == "COMMITTED"
    [work] = DispatchStore(load_registry(registry_path(settings)).state_dir).recent()
    assert (work.kind, work.node_id, work.state) == ("PRODUCT_RUN", device.code.node_id, DispatchState.SUCCEEDED)
    assert work.receipt_hash


@pytest.mark.parametrize(("level", "project"), [("CONFIDENTIAL", PROJECT_A), ("RESTRICTED", PROJECT_A), (None, PROJECT_A),
                                                ("made up", PROJECT_A), ("INTERNAL", PROJECT_B)])
def test_nothing_is_sent_above_the_level_or_for_another_project(home: tuple[Settings, Device], tmp_path: Path,
                                                               level: object, project: str) -> None:
    settings, device = home
    report = _run(settings, tmp_path, level, project)
    assert report.status.value != "COMMITTED" and report.final_result is not None
    assert not device.runtime.jobs._jobs and not (tmp_path / "workspace" / TARGET).exists()


def test_an_authorization_taken_back_counts_at_once(home: tuple[Settings, Device], tmp_path: Path) -> None:
    settings, device = home
    revoke_device(settings, device.code.node_id)
    assert _run(settings, tmp_path, "INTERNAL").status.value != "COMMITTED"
    assert not device.runtime.jobs._jobs
