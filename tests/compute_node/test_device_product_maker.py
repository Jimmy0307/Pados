"""``PADOS_PRODUCT_LOOP_PROVIDER=COMPUTE_NODE``: a governed run on a device that was added and authorized (TLS)."""
import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from device_support import PROJECT_A, PROJECT_B, Device, home_settings, serving, set_up

from pados.compute_node.approval_notice import TargetMode
from pados.compute_node.device_registry import load_registry, registry_path
from pados.compute_node.dispatch import DispatchState, DispatchStore
from pados.compute_node.enrolment import add_device, authorize_device, available_models, revoke_device
from pados.compute_node.product_maker import DeviceProductMaker
from pados.compute_node.targets import RuleStore, TargetRule, approval_notice
from pados.config import Settings
from pados.enterprise.classification import DataClassification
from pados.product_loop.device_approval import ApprovalNow, ApprovalReader, no_approval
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


def _line(settings: Settings, project: str = PROJECT_A) -> str:
    return "Make the brief." + approval_notice(settings, project_id=project, request_id=None,
                                              classification=DataClassification.PUBLIC)


def _run(settings: Settings, tmp_path: Path, level: object, project: str = PROJECT_A,
         source: ApprovalReader | None = None) -> ProductLoopReport:
    """``source``: what the run's approval says; by default it stands and names the devices the rule allows."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    said = _line(settings, project)
    gateway = InMemoryP6_19BStateGateway(tmp_path / "objects")
    maker: Any = DeviceProductMaker(workspace, settings=settings, classification_source=lambda _scope: level,
                                    approval_source=source or (lambda _ref, _project: ApprovalNow(said, None)))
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
    assert not work.answer_on_device and not list((device.config.state_dir / "artifacts").iterdir())


def _refused(settings: Settings, device: Device, tmp_path: Path, code: str, source: ApprovalReader | None = None) -> None:
    report = _run(settings, tmp_path, "INTERNAL", source=source)
    assert report.status.value == "AUTHORITY_BLOCK" and code in report.model_dump_json()
    assert not device.runtime.jobs._jobs and not (tmp_path / "workspace" / TARGET).exists()


def test_the_rule_only_this_computer_holds_for_a_run(home: tuple[Settings, Device], tmp_path: Path) -> None:
    settings, device = home
    said = _line(settings)
    RuleStore(load_registry(registry_path(settings)).state_dir).set("projects", PROJECT_A, TargetRule(TargetMode.LOCAL_ONLY))
    _refused(settings, device, tmp_path, "DEVICE_EXCLUDED_BY_RULE", lambda _ref, _project: ApprovalNow(said, None))


@pytest.mark.parametrize("words", ["", "Make the brief.", "Make the brief.\nother computers allowed (DEVICE_FIRST): {id}"])
def test_an_approval_that_names_no_device_sends_nothing(home: tuple[Settings, Device], tmp_path: Path, words: str) -> None:
    settings, device = home
    said = words.replace("{id}", device.code.node_id)
    _refused(settings, device, tmp_path, "DEVICE_NOT_COVERED_BY_APPROVAL", lambda _ref, _project: ApprovalNow(said, None))


def test_without_a_reader_of_approvals_nothing_is_sent(home: tuple[Settings, Device], tmp_path: Path) -> None:
    settings, device = home
    _refused(settings, device, tmp_path, "APPROVAL_NOT_APPROVED", no_approval)


@pytest.mark.parametrize("code", ["APPROVAL_REVOKED", "APPROVAL_EXPIRED"])
def test_an_approval_that_ends_before_the_answer_ends_the_run(home: tuple[Settings, Device], tmp_path: Path,
                                                             code: str) -> None:
    settings, device = home
    said = _line(settings)

    def source(_ref: str | None, _project: str) -> ApprovalNow:
        return ApprovalNow(said, code if device.runtime.jobs._jobs else None)

    report = _run(settings, tmp_path, "INTERNAL", source=source)
    assert report.status.value == "AUTHORITY_BLOCK" and code in report.model_dump_json()
    assert not (tmp_path / "workspace" / TARGET).exists()
    [work] = DispatchStore(load_registry(registry_path(settings)).state_dir).recent()
    assert (work.state, work.code) == (DispatchState.CANCELLED, code)
    assert not list((device.config.state_dir / "artifacts").iterdir())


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
