"""``still_allowed`` reads everything again and takes what it cannot read for a no; a device hears about ended work."""
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from device_support import PROJECT_A, Device, approved_for, device_chat, home_settings, serving, set_up

from pados.compute_node import chat_adapter
from pados.compute_node.approval_notice import TargetMode
from pados.compute_node.chat_adapter import DeviceCallFailed, DeviceWork
from pados.compute_node.device_registry import change_registry, load_registry, registry_path, with_node
from pados.compute_node.dispatch import DispatchState, DispatchStore
from pados.compute_node.enrolment import add_device, authorize_device, available_models, remove_device, revoke_device
from pados.compute_node.failures import NOT_PLAIN_TEXT, NodeExecutionError, plain_text
from pados.compute_node.failures import NotAllowed
from pados.compute_node.monitor import run_round
from pados.compute_node.permission import SendPermission, Standing
from pados.compute_node.registry import NodeClient, NodeClientError
from pados.compute_node.targets import RuleStore, TargetRule
from pados.config import Settings
from pados.enterprise.classification import DataClassification

INTERNAL, CONFIDENTIAL = DataClassification.INTERNAL, DataClassification.CONFIDENTIAL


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


def _work(device: Device) -> DeviceWork:
    return DeviceWork("job-1", device.code.node_id, PROJECT_A, INTERNAL, 20)


def _ask(settings: Settings, device: Device, standing: Callable[[], Standing] | None = None,
         routed: TargetMode | None = None) -> str:
    """The reason of a refusal, or an empty text."""
    given = standing or (lambda: approved_for(settings, _work(device)))
    try:
        SendPermission(settings, PROJECT_A, INTERNAL, given, "request-1", routed).still_allowed(device.code.node_id)
    except NotAllowed as exc:
        return str(exc.code)
    return ""


def _store(settings: Settings) -> DispatchStore:
    return DispatchStore(load_registry(registry_path(settings)).state_dir)


def _rule(settings: Settings, mode: TargetMode, node_id: str | None = None) -> None:
    RuleStore(load_registry(registry_path(settings)).state_dir).set("projects", PROJECT_A, TargetRule(mode, node_id))


def test_the_rule_is_read_again(device: Device, settings: Settings) -> None:
    assert _ask(settings, device) == ""
    _rule(settings, TargetMode.DEVICE_ONLY, device.code.node_id)
    assert _ask(settings, device, routed=TargetMode.DEVICE_FIRST) == ""
    _rule(settings, TargetMode.DEVICE_ONLY, "lcn-" + "0" * 20)
    assert _ask(settings, device) == "DEVICE_EXCLUDED_BY_RULE"
    _rule(settings, TargetMode.LOCAL_FIRST)
    assert _ask(settings, device, routed=TargetMode.LOCAL_FIRST) == ""
    assert _ask(settings, device, routed=TargetMode.DEVICE_FIRST) == "DEVICE_EXCLUDED_BY_RULE"  # narrowed since


def test_the_level_and_the_ceiling_are_read_again(device: Device, settings: Settings) -> None:
    good = approved_for(settings, _work(device))
    assert _ask(settings, device, lambda: replace(good, level=CONFIDENTIAL)) == "DEVICE_NOT_ALLOWED_FOR_THIS_CLASSIFICATION"
    path = registry_path(settings)
    node = load_registry(path).get(device.code.node_id)
    change_registry(path, lambda registry: with_node(registry, node.model_copy(
        update={"max_classification": DataClassification.PUBLIC})))
    assert _ask(settings, device) == "DEVICE_NOT_ALLOWED_FOR_THIS_CLASSIFICATION"


def test_what_cannot_be_read_allows_nothing(device: Device, settings: Settings) -> None:
    def broken() -> Standing:
        raise OSError("the database is away")

    good = approved_for(settings, _work(device))
    assert _ask(settings, device, broken) == "DEVICE_PERMISSION_UNREADABLE"
    rules = RuleStore(load_registry(registry_path(settings)).state_dir)
    rules.path.write_text("{broken", encoding="utf-8")
    assert _ask(settings, device, lambda: good) == "DEVICE_EXCLUDED_BY_RULE"
    rules.path.unlink()
    registry_path(settings).write_text("{broken", encoding="utf-8")
    assert _ask(settings, device, lambda: good) == "DEVICE_PERMISSION_UNREADABLE"


def test_another_certificate_or_a_model_taken_away_ends_a_call_in_progress(device: Device, settings: Settings) -> None:
    standing = approved_for(settings, _work(device))
    allowed = SendPermission(settings, PROJECT_A, INTERNAL, lambda: standing)
    node = load_registry(registry_path(settings)).get(device.code.node_id)
    allowed.still_allowed(node.node_id, used=node, model_id=node.allowed_models[0])
    with pytest.raises(NotAllowed, match="DEVICE_IDENTITY_CHANGED"):
        allowed.still_allowed(node.node_id, used=node.model_copy(update={"tls_certificate": "another"}))
    with pytest.raises(NotAllowed, match="DEVICE_MODEL_NOT_AUTHORIZED"):
        allowed.still_allowed(node.node_id, used=node, model_id="other/model@1")


# -- what the device is told ---------------------------------------------------------------------------------------

def test_work_whose_job_id_never_arrived_waits_for_the_devices_word(device: Device, settings: Settings,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    execute = NodeClient.execute

    def lost(self: NodeClient, request: dict[str, object]) -> dict[str, object]:
        execute(self, request)  # the device has it, and its answer never comes back
        raise NodeClientError("NODE_OFFLINE")

    def away(_self: NodeClient, _request_id: str) -> dict[str, object]:
        raise NodeClientError("NODE_OFFLINE")

    stop: list[bool] = []
    monkeypatch.setattr(NodeClient, "execute", lost)
    monkeypatch.setattr(chat_adapter, "POLL_SECONDS", 0.05)
    with monkeypatch.context() as patch:
        patch.setattr(NodeClient, "cancel_request", away)
        provider = device_chat(settings, _work(device), cancelled=lambda: bool(stop) or bool(stop.append(True)))
        with pytest.raises(DeviceCallFailed):
            provider.run("text")
        item = _store(settings).load(_work(device).request_id)
        assert item is not None and (item.state, item.device_job_id) == (DispatchState.CANCEL_PENDING, None)
    run_round(settings, lambda *_: False)
    item = _store(settings).load(_work(device).request_id)
    assert item is not None and item.state is DispatchState.CANCELLED
    assert not list((device.config.state_dir / "artifacts").iterdir())


def test_a_removed_device_cannot_confirm_any_more_and_the_file_says_so(device: Device, settings: Settings) -> None:
    device_chat(settings, _work(device)).run("text")
    store = _store(settings)
    done = store.load(_work(device).request_id)
    assert done is not None
    store.save(replace(done, state=DispatchState.CANCEL_PENDING))
    remove_device(settings, device.code.node_id)
    run_round(settings, lambda *_: False)
    item = store.load(done.request_id)
    assert item is not None
    assert (item.state, item.code) == (DispatchState.CANCELLED, "DEVICE_REMOVED_BEFORE_IT_CONFIRMED")


def test_a_revoked_device_still_hears_that_its_work_ended(device: Device, settings: Settings) -> None:
    device_chat(settings, _work(device)).run("text")
    store = _store(settings)
    done = store.load(_work(device).request_id)
    assert done is not None
    store.save(replace(done, state=DispatchState.CANCEL_PENDING))
    revoke_device(settings, device.code.node_id)
    run_round(settings, lambda *_: False)
    item = store.load(done.request_id)
    assert item is not None and item.state is DispatchState.CANCELLED
    assert not list((device.config.state_dir / "artifacts").iterdir())


@pytest.mark.parametrize("answer", [b"a\x00b", b"a\x1b[31mb", "a\u009bb".encode(), b"\xff\xfe"])
def test_an_answer_that_is_not_plain_text_is_refused(answer: bytes) -> None:
    with pytest.raises(NodeExecutionError, match=NOT_PLAIN_TEXT):
        plain_text(answer)


def test_line_ends_and_other_languages_are_plain_text() -> None:
    assert plain_text("摘要：\r\n\t好 🙂\n".encode()) == "摘要：\r\n\t好 🙂\n"
